"""Unattended daily run: download, calculate, analyze, then email the reports.

Run ``python -m src.daily_report --help`` for options. Settings that hold
secrets come from environment variables so they never live in the repository:

* ``SHIOAJI_API_KEY`` / ``SHIOAJI_SECRET_KEY`` - used when ``--api-key`` is
  not given.
* ``SMTP_USERNAME`` / ``SMTP_PASSWORD`` - SMTP login (for Gmail, an app
  password). ``MAIL_TO`` defaults to ``SMTP_USERNAME``; ``SMTP_HOST`` and
  ``SMTP_PORT`` default to Gmail's SSL endpoint.

On a weekday without that day's quotes (a market holiday) a short notice is
sent instead of the reports. Any failure sends an error email and exits 1.

GitHub sometimes delays or drops scheduled runs, so the workflow also runs
later as a catch-up. Every emailed report (or holiday notice) is recorded in
the price cache, and ``--skip-if-sent`` makes those catch-up runs exit quietly
once the day's email went out. A run that starts soon after the close may find
the day's quotes not published yet; it leaves the day to a later run instead
of taking it for a holiday.

Friday's report is sent on Sunday, so that it is near the top of the inbox on
Monday morning.
"""

from __future__ import annotations

import argparse
import datetime
import io
import logging
import os
import re
import smtplib
import sqlite3
import sys
import tempfile
import time
import traceback
import zipfile
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path

import pandas as pd
import yaml

from src import workflow
from src.allocation import AllocationPlan
from src.clock import taipei_now, taipei_today
from src.constants import (
    ANALYSIS_REPORT_FILENAME_SUFFIX,
    ANALYZE_RESULT_FILENAME_SUFFIX,
    SHEET_CLOSE_PRICES,
    SHEET_US_MARKET,
    STOCK_DATA_FILENAME_SUFFIX,
)
from src.data_processor import DateCalculator
from src.gui_forms import DEFAULT_ENABLED_TRACKERS, FORMS
from src.paths import dated_output
from src.retriever import Retriever, default_price_cache_path
from src.suggestions import (
    BUY_MIN_CLOSED_TRADES,
    BUY_WIN_RATE_THRESHOLD,
    SELL_GROSS_RETURN_THRESHOLD,
    VOLATILITY_RANK,
    RankDisplay,
    TradeSuggestions,
    build_trade_suggestions,
)

logger = logging.getLogger(__name__)

GENERATED_API_KEY_NAME = "DailyReport"
# Larger HTML reports are zipped so the attachment stays well under Gmail's
# 25 MB limit (base64 adds about a third).
HTML_ZIP_THRESHOLD_BYTES = 8 * 1024 * 1024
# Suggestions listed in the email body; the attached report has all of them.
MAX_LISTED_SUGGESTIONS = 20
CATCH_UP_NOTE = "（主要排程沒有準時執行，這封由稍晚的補跑排程寄出。）"
# The day's closes are final only after this; an email sent earlier for that
# day had no real data.
SESSION_FINAL_TIME = Retriever.SESSION_FINAL_TIME
# Quotes can be published a while after that; only from this time does a day
# without quotes count as a holiday.
QUOTES_PUBLISHED_TIME = datetime.time(17, 0)
# datetime.date.weekday() values.
FRIDAY, SATURDAY = 4, 5
# Seconds to wait before each further attempt to send an email.
MAIL_RETRY_DELAYS = (10, 60, 180)


@dataclass(frozen=True)
class MailSettings:
    host: str
    port: int
    username: str
    password: str
    recipient: str  # one or more addresses, ", "-separated

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> MailSettings:
        """Read SMTP settings; raises ``ValueError`` naming missing variables."""
        missing = [name for name in ("SMTP_USERNAME", "SMTP_PASSWORD") if not env.get(name)]
        if missing:
            raise ValueError("缺少寄信設定的環境變數：" + "、".join(missing))
        username = env["SMTP_USERNAME"]
        return cls(
            host=env.get("SMTP_HOST") or "smtp.gmail.com",
            port=int(env.get("SMTP_PORT") or 465),
            username=username,
            password=env["SMTP_PASSWORD"],
            recipient=", ".join(parse_recipients(env.get("MAIL_TO") or username)),
        )


_ADDRESS = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+")


def parse_recipients(raw: str) -> list[str]:
    """Split ``MAIL_TO`` on commas, semicolons or newlines.

    Raises:
        ValueError: If an entry is not a plain email address, so a typo never
            silently drops a recipient.
    """
    addresses = [part.strip() for part in re.split(r"[,;\n]", raw) if part.strip()]
    invalid = [address for address in addresses if not _ADDRESS.fullmatch(address)]
    if invalid or not addresses:
        raise ValueError("MAIL_TO 收件人格式不正確：" + ("、".join(invalid) or "（空白）"))
    return addresses


@dataclass(frozen=True)
class DailyResult:
    """What the run produced: reports for a trading day, or a holiday."""

    report_date: datetime.date
    traded: bool
    analyze_result: Path | None = None
    report: Path | None = None


def form_default(key: str) -> str:
    """The GUI's default for a form field, so the daily run matches the GUI."""
    for form in FORMS:
        for field in form.fields:
            if field.key == key:
                return field.default
    raise KeyError(key)


def write_api_key_file(env: Mapping[str, str], directory: Path) -> Path:
    """Write Shioaji credentials from the environment to a YAML file."""
    missing = [name for name in ("SHIOAJI_API_KEY", "SHIOAJI_SECRET_KEY") if not env.get(name)]
    if missing:
        raise ValueError("缺少 Shioaji 憑證環境變數：" + "、".join(missing))
    path = directory / "api_key.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                GENERATED_API_KEY_NAME: {
                    "api_key": env["SHIOAJI_API_KEY"],
                    "secret_key": env["SHIOAJI_SECRET_KEY"],
                }
            }
        ),
        encoding="utf-8",
    )
    return path


def _report_log(connection: sqlite3.Connection) -> None:
    connection.execute(
        "CREATE TABLE IF NOT EXISTS daily_report_log "
        "(report_date TEXT PRIMARY KEY, sent_at TEXT NOT NULL)"
    )


def report_already_sent(cache_path: Path, report_date: datetime.date) -> bool:
    """Whether the email for ``report_date`` was sent by an earlier run.

    An email sent before that day's session was final does not count: it
    could only say there was no data yet.
    """
    if not cache_path.is_file():
        return False
    final = datetime.datetime.combine(report_date, SESSION_FINAL_TIME)
    with closing(sqlite3.connect(cache_path)) as connection:
        _report_log(connection)
        row = connection.execute(
            "SELECT 1 FROM daily_report_log WHERE report_date = ? AND sent_at >= ?",
            (report_date.isoformat(), final.isoformat(timespec="seconds")),
        ).fetchone()
    return row is not None


def scheduled_report_date(now: datetime.datetime | None = None) -> datetime.date:
    """The day an automatic run reports on.

    GitHub has started the evening schedule hours late, past midnight. A run
    that starts before today's session is final, or on a weekend, belongs to
    the previous weekday, not to a today that has no data.

    Friday's report is held until Sunday. Until then an automatic run still
    belongs to Thursday, whose own run may have started late.
    """
    current = taipei_now(now)
    day = current.date()
    if current.time() < SESSION_FINAL_TIME:
        day -= datetime.timedelta(days=1)
    while day.weekday() >= 5:
        day -= datetime.timedelta(days=1)
    if day.weekday() == FRIDAY and current.weekday() in (FRIDAY, SATURDAY):
        day -= datetime.timedelta(days=1)
    return day


def quotes_may_be_late(
    report_date: datetime.date, now: datetime.datetime | None = None
) -> bool:
    """Whether missing quotes for ``report_date`` may just not be out yet."""
    return taipei_now(now) < datetime.datetime.combine(report_date, QUOTES_PUBLISHED_TIME)


def record_report_sent(
    cache_path: Path, report_date: datetime.date, sent_at: datetime.datetime
) -> None:
    with closing(sqlite3.connect(cache_path)) as connection, connection:
        _report_log(connection)
        connection.execute(
            "INSERT OR REPLACE INTO daily_report_log (report_date, sent_at) VALUES (?, ?)",
            (report_date.isoformat(), sent_at.isoformat(timespec="seconds")),
        )


def has_session(stock_data: Path, report_date: datetime.date) -> bool:
    """Whether the downloaded close prices include ``report_date``."""
    closes = pd.read_excel(stock_data, sheet_name=SHEET_CLOSE_PRICES)
    return any(
        DateCalculator.parse_date(str(column)) == report_date
        for column in closes.columns
    )


def run_daily_analysis(
    report_date: datetime.date,
    stock_list: Path,
    api_key: Path,
    api_key_name: str,
    skip_download: bool = False,
) -> DailyResult:
    """Download, check for a trading session, then calculate and analyze."""
    date_text = report_date.isoformat()
    if not skip_download:
        workflow.download_data(
            from_list=str(stock_list),
            date=date_text,
            data_duration=int(form_default("data_duration")),
            api_key=str(api_key),
            api_key_name=api_key_name,
        )
    if not has_session(dated_output(date_text, STOCK_DATA_FILENAME_SUFFIX), report_date):
        logger.warning("%s 沒有交易資料", date_text)
        return DailyResult(report_date, traded=False)
    workflow.calculate(
        date=date_text,
        calculate_duration=int(form_default("calculate_duration")),
    )
    workflow.analyze(
        date=date_text,
        vip=None,
        enabled_trackers=list(DEFAULT_ENABLED_TRACKERS),
    )
    return DailyResult(
        report_date,
        traded=True,
        analyze_result=dated_output(date_text, ANALYZE_RESULT_FILENAME_SUFFIX),
        report=dated_output(date_text, ANALYSIS_REPORT_FILENAME_SUFFIX),
    )


def _us_market_lines(analyze_result: Path) -> list[str]:
    try:
        moves = pd.read_excel(analyze_result, sheet_name=SHEET_US_MARKET)
    except ValueError:
        return ["（無資料）"]
    if moves.empty:
        return ["（無法取得美股資料）"]
    session = moves.iloc[0]["美股交易日"]
    return [f"美股交易日 {session}"] + [
        f"  {row['指數']}：{row['收盤']:,.2f}（{row['漲跌幅(%)']:+.2f}%）"
        for _, row in moves.iterrows()
    ]


def _target_text(
    target_price: float | None, upside: float | None = None, label: str = "目標價"
) -> str:
    if target_price is None:
        return ""
    return f"｜{label} {target_price:,.2f}" + (
        "" if upside is None else f"（{upside:+.2f}%）"
    )


def _allocation_lines(plan: AllocationPlan, rank: RankDisplay = VOLATILITY_RANK) -> list[str]:
    config = plan.config
    order = "波動度" if not rank.custom else rank.description
    lines = [
        f"今日資金配置（可用資金 {config.cash:,.0f} 元、每筆 {config.amount_per_buy:,.0f} 元；"
        f"今天出現買入訊號的買入建議依{order}由高到低，可買零股）"
    ]
    lines += [
        f"  {rank}. {item.suggestion.code} {item.suggestion.name}｜{item.shares:,} 股"
        f"｜約 {item.estimated_cost:,.0f} 元｜收盤 {item.suggestion.close_price:,.10g}"
        for rank, item in enumerate(plan.buys, start=1)
    ] or ["  （今天沒有出現買入訊號的買入建議）"]
    if plan.buys:
        lines.append(f"  合計約 {plan.total_cost:,.0f} 元")
    if plan.waiting:
        lines.append(
            "  資金不足、依序候補："
            + "、".join(f"{s.code} {s.name}" for s in plan.waiting)
        )
    return lines


def _suggestion_lines(suggestions: TradeSuggestions) -> list[str]:
    rank = suggestions.rank
    lines = (
        _allocation_lines(suggestions.allocation, rank) if suggestions.allocation else []
    )
    order = "波動度" if not rank.custom else rank.description
    condition = (
        "" if suggestions.filter_text is None else f"且符合 {suggestions.filter_text}"
    )
    lines += [
        f"買入建議（{len(suggestions.buys)} 檔；最近連續買入、已平倉 ≥ "
        f"{BUY_MIN_CLOSED_TRADES} 筆且勝率 > {BUY_WIN_RATE_THRESHOLD:.1f}%{condition}；"
        f"同一天依{order}由高到低）"
    ]
    lines += [
        f"  {s.code} {s.name}｜最近買入 {s.signal_date}（連續 {s.buy_count} 次）"
        f"｜收盤 {s.close_price:,.10g}{_target_text(s.target_price, s.target_upside_percent)}"
        f"｜勝率 {s.win_rate:.1f}%（{s.wins}/{s.closed_trades}）"
        f"｜累計淨報酬 {s.cumulative_net_return:+.2f}%"
        for s in suggestions.buys[:MAX_LISTED_SUGGESTIONS]
    ] or ["  （無）"]
    if suggestions.filtered_out:
        lines.append(
            "  不符合篩選條件而排除："
            + "、".join(f"{s.code} {s.name}" for s in suggestions.filtered_out)
        )
    lines.append(
        f"賣出建議（{len(suggestions.sells)} 檔；最近連續賣出且毛報酬 > "
        f"{SELL_GROSS_RETURN_THRESHOLD:.0f}%）"
    )
    lines += [
        f"  {s.code} {s.name}｜賣出 {s.sell_date} 收盤 {s.sell_price:,.10g}"
        f"｜前段 {s.buy_count} 次買入均價 {s.average_buy_price:,.2f}"
        f"{_target_text(s.target_price, label='買入目標價')}"
        f"｜毛報酬 {s.gross_return_percent:+.2f}%"
        for s in suggestions.sells[:MAX_LISTED_SUGGESTIONS]
    ] or ["  （無）"]
    if max(len(suggestions.buys), len(suggestions.sells)) > MAX_LISTED_SUGGESTIONS:
        lines.append(
            f"（各列出前 {MAX_LISTED_SUGGESTIONS} 檔；完整清單見附件報告的「買賣建議」）"
        )
    return lines


def _attachment(path: Path) -> tuple[bytes, str, str, str]:
    """``(data, maintype, subtype, filename)`` of the HTML report; a large one
    is zipped."""
    data = path.read_bytes()
    if len(data) <= HTML_ZIP_THRESHOLD_BYTES:
        return data, "text", "html", path.name
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(path.name, data)
    return buffer.getvalue(), "application", "zip", f"{path.stem}.zip"


def build_report_email(
    result: DailyResult,
    settings: MailSettings,
    suggestions: TradeSuggestions | None = None,
    note: str | None = None,
) -> EmailMessage:
    """The daily email: reports with a summary, or a holiday notice.

    ``note`` opens the body, e.g. :data:`CATCH_UP_NOTE`.
    """
    opening = "" if note is None else f"{note}\n\n"
    date_text = result.report_date.isoformat()
    message = EmailMessage()
    message["From"] = settings.username
    message["To"] = settings.recipient
    if not result.traded:
        message["Subject"] = f"台股每日分析 {date_text}｜今日無交易資料"
        message.set_content(
            f"{opening}{date_text} 沒有取得台股當日交易資料（可能是休市日），因此未產生分析報告。\n"
            "排程仍正常運作，下一個交易日會照常寄出報告。\n"
        )
        return message

    assert result.analyze_result is not None and result.report is not None
    suggestions = suggestions or build_trade_suggestions(result.analyze_result)
    data, maintype, subtype, filename = _attachment(result.report)
    message["Subject"] = (
        f"台股每日分析 {date_text}｜買入建議 {len(suggestions.buys)} 檔、"
        f"賣出建議 {len(suggestions.sells)} 檔"
    )
    body = [
        f"台股每日分析報告 {date_text}",
        "",
        "【前一交易日美股】",
        *_us_market_lines(result.analyze_result),
        "",
        *_suggestion_lines(suggestions),
        "",
        f"附件：{filename}（用瀏覽器開啟，含產業資金流向、整體績效、買賣建議與各股圖表）",
    ]
    if subtype == "zip":
        body.append("（報告檔案較大，已壓縮成 zip，解壓縮後即可用瀏覽器開啟。）")
    message.set_content(opening + "\n".join(body) + "\n")
    message.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
    return message


def build_failure_email(
    report_date: datetime.date,
    error: BaseException,
    settings: MailSettings,
) -> EmailMessage:
    message = EmailMessage()
    message["From"] = settings.username
    message["To"] = settings.recipient
    message["Subject"] = f"台股每日分析 {report_date.isoformat()}｜執行失敗"
    details = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    message.set_content(
        f"{report_date.isoformat()} 的每日分析執行失敗：{error}\n\n"
        "請到 GitHub repo 的 Actions 頁面查看完整紀錄。\n\n"
        f"{details[-4000:]}"
    )
    return message


def _is_temporary_mail_error(error: OSError) -> bool:
    """Whether sending again may work: not for a rejected login, sender or
    recipient, nor for any other permanent (5xx) reply."""
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        return all(code < 500 for code, _ in error.recipients.values())
    if isinstance(error, smtplib.SMTPResponseException):
        return error.smtp_code < 500
    return not isinstance(error, smtplib.SMTPNotSupportedError)


def send_email(message: EmailMessage, settings: MailSettings) -> None:
    """Send ``message``, trying again after a temporary failure so that a
    network hiccup does not throw away the finished analysis."""
    for attempt, delay in enumerate((*MAIL_RETRY_DELAYS, None), start=1):
        try:
            _send_once(message, settings)
            return
        except OSError as error:  # includes every smtplib exception
            if delay is None or not _is_temporary_mail_error(error):
                raise
            logger.warning("寄信失敗（第 %s 次），%s 秒後重試：%s", attempt, delay, error)
            time.sleep(delay)


def _send_once(message: EmailMessage, settings: MailSettings) -> None:
    with smtplib.SMTP_SSL(settings.host, settings.port, timeout=60) as smtp:
        smtp.login(settings.username, settings.password)
        smtp.send_message(message)


def _deliver(
    message: EmailMessage,
    settings: MailSettings | None,
    report_date: datetime.date,
) -> None:
    """Send ``message``, or save it as an .eml file when ``settings`` is None."""
    if settings is None:
        path = dated_output(report_date.isoformat(), "_daily_report.eml")
        path.write_bytes(bytes(message))
        logger.info("Dry run: email saved to %s", path)
        return
    send_email(message, settings)
    logger.info("Email sent to %s: %s", settings.recipient, message["Subject"])


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the daily analysis and email the reports.")
    parser.add_argument("--date", type=datetime.date.fromisoformat,
                        help="Report date YYYY-MM-DD (default: today in Taiwan).")
    parser.add_argument("--stock-list", type=Path, default=Path("etf_200.xlsx"))
    parser.add_argument("--api-key", type=Path,
                        help="Shioaji credential YAML (default: built from SHIOAJI_* env vars).")
    parser.add_argument("--api-key-name", default=None,
                        help="Credential section in --api-key (default: the GUI default).")
    parser.add_argument("--skip-download", action="store_true",
                        help="Reuse an existing output/{date}_stock_data.xlsx.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Save the email as an .eml file instead of sending it.")
    parser.add_argument("--skip-if-sent", action="store_true",
                        help="Exit without running when this date's email was already sent.")
    parser.add_argument("--catch-up", action="store_true",
                        help="Say in the email that the main schedule did not run.")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    args = parse_args(argv)
    report_date = args.date or (scheduled_report_date() if args.skip_if_sent else taipei_today())
    settings = None if args.dry_run else MailSettings.from_env(env)
    cache_path = default_price_cache_path()
    if args.skip_if_sent and report_already_sent(cache_path, report_date):
        logger.info("%s 的報告已經寄出，略過這次執行", report_date)
        return 0

    try:
        with tempfile.TemporaryDirectory() as secrets_dir:
            if args.api_key is not None:
                api_key, api_key_name = args.api_key, args.api_key_name or form_default("api_key_name")
            elif args.skip_download:
                api_key, api_key_name = Path(), ""
            else:
                api_key = write_api_key_file(env, Path(secrets_dir))
                api_key_name = GENERATED_API_KEY_NAME
            result = run_daily_analysis(
                report_date, args.stock_list, api_key, api_key_name, args.skip_download
            )
        # Not proof of a holiday, so a later run must still try this day.
        undecided = not result.traded and quotes_may_be_late(report_date)
        if undecided and args.skip_if_sent:
            logger.warning("%s 的行情可能還沒公布，這次不寄信，留給之後的排程", report_date)
            return 0
        _deliver(
            build_report_email(
                result,
                settings or _dry_run_settings(),
                note=CATCH_UP_NOTE if args.catch_up else None,
            ),
            settings,
            report_date,
        )
        if settings is not None and not undecided:
            record_report_sent(cache_path, report_date, taipei_now())
    except Exception as error:
        logger.exception("Daily report failed for %s", report_date)
        try:
            _deliver(
                build_failure_email(report_date, error, settings or _dry_run_settings()),
                settings,
                report_date,
            )
        except Exception:
            logger.exception("Could not send the failure email")
        return 1
    return 0


def _dry_run_settings() -> MailSettings:
    return MailSettings("localhost", 0, "daily-report@localhost", "", "daily-report@localhost")


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    sys.exit(main())
