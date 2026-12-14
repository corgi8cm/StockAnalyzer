import datetime
import email
import email.utils
import io
import re
import smtplib
import subprocess
import zipfile
from email import policy
from pathlib import Path

import pandas as pd
import pytest
import yaml

from src import daily_report
from src.allocation import plan_allocation
from src.api import ConfigLoader
from src.clock import TAIPEI
from src.daily_report import DailyResult, MailSettings
from src.models import AllocationConfig
from src.suggestions import BuySuggestion, SellSuggestion, TradeSuggestions

ROOT = Path(__file__).resolve().parents[1]
D = datetime.date
SETTINGS = MailSettings("smtp.example.com", 465, "me@example.com", "app-password", "me@example.com")
ENV = {
    "SMTP_USERNAME": "me@example.com",
    "SMTP_PASSWORD": "app-password",
    "SHIOAJI_API_KEY": "key",
    "SHIOAJI_SECRET_KEY": "secret",
}


# --- Settings ----------------------------------------------------------------

def test_mail_settings_default_to_gmail_and_self() -> None:
    assert MailSettings.from_env(ENV) == MailSettings(
        "smtp.gmail.com", 465, "me@example.com", "app-password", "me@example.com"
    )


def test_mail_settings_accept_overrides_and_blank_recipient() -> None:
    env = {**ENV, "SMTP_HOST": "mail.example.com", "SMTP_PORT": "2465", "MAIL_TO": "you@example.com"}

    assert MailSettings.from_env(env) == MailSettings(
        "mail.example.com", 2465, "me@example.com", "app-password", "you@example.com"
    )
    assert MailSettings.from_env({**ENV, "MAIL_TO": ""}).recipient == "me@example.com"


def test_mail_settings_name_missing_variables() -> None:
    with pytest.raises(ValueError, match="SMTP_USERNAME、SMTP_PASSWORD"):
        MailSettings.from_env({})


def test_form_defaults_follow_gui() -> None:
    assert daily_report.form_default("data_duration") == "650"
    assert daily_report.form_default("calculate_duration") == "540"
    with pytest.raises(KeyError):
        daily_report.form_default("no_such_field")


def test_api_key_file_is_readable_by_config_loader(tmp_path: Path) -> None:
    path = daily_report.write_api_key_file(ENV, tmp_path)

    assert ConfigLoader.get_api_key(path, daily_report.GENERATED_API_KEY_NAME) == {
        "api_key": "key",
        "secret_key": "secret",
    }


def test_api_key_file_requires_both_secrets(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="SHIOAJI_SECRET_KEY"):
        daily_report.write_api_key_file({"SHIOAJI_API_KEY": "key"}, tmp_path)


# --- Daily run ------------------------------------------------------------------

def _write_stock_data(directory: Path, report_date: str, dates: list[str]) -> None:
    (directory / "output").mkdir(exist_ok=True)
    pd.DataFrame([["0050", "ETF", *range(len(dates))]], columns=["code", "name", *dates]).to_excel(
        directory / "output" / f"{report_date}_stock_data.xlsx", sheet_name="Close Prices",
        index=False,
    )


@pytest.fixture
def workflow_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, object]]]:
    calls: list[tuple[str, dict[str, object]]] = []
    for name in ("download_data", "calculate", "analyze"):
        monkeypatch.setattr(
            daily_report.workflow, name,
            lambda name=name, **kwargs: calls.append((name, kwargs)),
        )
    return calls


def test_has_session(tmp_path: Path) -> None:
    _write_stock_data(tmp_path, "2026-10-30", ["20261029", "20261030"])
    path = tmp_path / "output" / "2026-10-30_stock_data.xlsx"

    assert daily_report.has_session(path, D(2026, 10, 30))
    assert not daily_report.has_session(path, D(2026, 10, 31))


def test_trading_day_runs_download_calculate_analyze_with_gui_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workflow_calls: list
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_stock_data(tmp_path, "2026-10-30", ["20261029", "20261030"])

    result = daily_report.run_daily_analysis(
        D(2026, 10, 30), Path("etf_200.xlsx"), Path("key.yaml"), "DailyReport"
    )

    assert result == DailyResult(
        D(2026, 10, 30), True,
        Path("output/2026-10-30_analyze_result.xlsx"), Path("output/2026-10-30_analysis_report.html"),
    )
    assert workflow_calls == [
        ("download_data", {"from_list": "etf_200.xlsx", "date": "2026-10-30",
                           "data_duration": 650, "api_key": "key.yaml",
                           "api_key_name": "DailyReport"}),
        ("calculate", {"date": "2026-10-30", "calculate_duration": 540}),
        ("analyze", {"date": "2026-10-30", "vip": None,
                     "enabled_trackers": [
                         "Drawdown Refill", "Bottom Rebound", "Top Pullback",
                         "Volume & Chip Oscillation",
                     ]}),
    ]


def test_holiday_skips_calculation_and_analysis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workflow_calls: list
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_stock_data(tmp_path, "2026-10-30", ["20261028", "20261029"])

    result = daily_report.run_daily_analysis(D(2026, 10, 30), Path("l.xlsx"), Path("k"), "n")

    assert result == DailyResult(D(2026, 10, 30), traded=False)
    assert [name for name, _ in workflow_calls] == ["download_data"]


def test_skip_download_reuses_existing_stock_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workflow_calls: list
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_stock_data(tmp_path, "2026-10-30", ["20261030"])

    daily_report.run_daily_analysis(D(2026, 10, 30), Path("l"), Path("k"), "n", skip_download=True)

    assert [name for name, _ in workflow_calls] == ["calculate", "analyze"]


# --- Email content -------------------------------------------------------------------

def _reports(tmp_path: Path, html: str = "<html>chart</html>", us_sheet: bool = True) -> DailyResult:
    workbook = tmp_path / "2026-10-30_analyze_result.xlsx"
    with pd.ExcelWriter(workbook) as writer:
        pd.DataFrame({"x": [1]}).to_excel(writer, sheet_name="Analyze Result", index=False)
        if us_sheet:
            pd.DataFrame(
                [{"指數": "S&P 500", "代號": "^GSPC", "美股交易日": "2026-10-29",
                  "收盤": 7743.98, "漲跌": 21.38, "漲跌幅(%)": 0.28},
                 {"指數": "費城半導體", "代號": "^SOX", "美股交易日": "2026-10-29",
                  "收盤": 11000.0, "漲跌": -200.0, "漲跌幅(%)": -1.79}]
            ).to_excel(writer, sheet_name="前一交易日美股", index=False)
    chart = tmp_path / "2026-10-30_analysis_report.html"
    chart.write_text(html, encoding="utf-8")
    return DailyResult(D(2026, 10, 30), True, workbook, chart)


def _sell(code: str, name: str, day: datetime.date, target: float | None = None) -> SellSuggestion:
    return SellSuggestion(code, name, day, 581.0, 7, D(2026, 8, 21), D(2026, 10, 2),
                          482.79, 20.34, "", target_price=target)


SUGGESTIONS = TradeSuggestions(
    buys=[BuySuggestion("3017", "奇鋐", D(2026, 10, 30), 3085.0, 5, 100.0, 13, 13, 142.28, ""),
          BuySuggestion("2330", "台積電", D(2026, 10, 15), 1000.0, 1, 90.0, 10, 9, 10.0, "")],
    sells=[_sell("4958", "臻鼎-KY", D(2026, 10, 30)), _sell("2317", "鴻海", D(2026, 10, 12))],
)


def _parse(message: email.message.EmailMessage) -> email.message.EmailMessage:
    return email.message_from_bytes(bytes(message), policy=policy.default)


def test_report_email_has_summary_and_only_the_html_report(tmp_path: Path) -> None:
    message = _parse(daily_report.build_report_email(_reports(tmp_path), SETTINGS, SUGGESTIONS))

    assert message["Subject"] == "台股每日分析 2026-10-30｜今日賣出 1 檔、買進 1 檔"
    assert (message["From"], message["To"]) == ("me@example.com", "me@example.com")
    body = message.get_body(preferencelist=("plain",)).get_content()
    assert "美股交易日 2026-10-29" in body
    assert "  S&P 500：7,743.98（+0.28%）" in body
    assert "  費城半導體：11,000.00（-1.79%）" in body
    assert "  1. 3017 奇鋐｜3 股｜約 9,268 元｜收盤 3,085｜勝率 100.0%（13/13）" in body
    assert "  4958 臻鼎-KY｜賣出收盤 581｜前段 7 次買入均價 482.79｜毛報酬 +20.34%" in body
    # Earlier signals are only counted.
    assert "2330 台積電" not in body and "2317 鴻海" not in body
    assert "先前的訊號：賣出 1 檔、買入 1 檔" in body
    assert body.index("【今日賣出】") < body.index("【今日買進】") < body.index("【前一交易日美股】")
    assert "zip" not in body
    attachments = {part.get_filename(): part for part in message.iter_attachments()}
    assert set(attachments) == {"2026-10-30_analysis_report.html"}
    assert attachments["2026-10-30_analysis_report.html"].get_content_type() == "text/html"
    assert attachments["2026-10-30_analysis_report.html"].get_content() == "<html>chart</html>"
    assert "附件：2026-10-30_analysis_report.html" in body


def test_report_email_zips_large_html(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(daily_report, "HTML_ZIP_THRESHOLD_BYTES", 10)
    html = "<html>" + "x" * 1000 + "</html>"

    message = _parse(
        daily_report.build_report_email(_reports(tmp_path, html), SETTINGS, SUGGESTIONS)
    )

    attachments = {part.get_filename(): part for part in message.iter_attachments()}
    archive = attachments["2026-10-30_analysis_report.zip"]
    assert archive.get_content_type() == "application/zip"
    with zipfile.ZipFile(io.BytesIO(archive.get_content())) as zipped:
        assert zipped.read("2026-10-30_analysis_report.html").decode("utf-8") == html
    assert "已壓縮成 zip" in message.get_body(preferencelist=("plain",)).get_content()


def test_report_email_lists_at_most_20_suggestions(tmp_path: Path) -> None:
    buys, sells = SUGGESTIONS.buys[:1] * 25, SUGGESTIONS.sells[:1] * 25
    many = TradeSuggestions(
        buys, sells, plan_allocation(buys, D(2026, 10, 30), AllocationConfig(300_000, 10_000))
    )

    body = _parse(
        daily_report.build_report_email(_reports(tmp_path), SETTINGS, many)
    ).get_body(preferencelist=("plain",)).get_content()

    assert body.count("3017 奇鋐") == body.count("4958 臻鼎-KY") == 20
    assert body.count("只列前 20 檔，其餘見附件報告") == 2
    assert "【今日賣出】25 檔" in body and "【今日買進】25 檔" in body


@pytest.mark.parametrize("us_sheet", [False, True])
def test_report_email_without_us_market_data(tmp_path: Path, us_sheet: bool) -> None:
    result = _reports(tmp_path, us_sheet=us_sheet)
    if us_sheet:
        with pd.ExcelWriter(result.analyze_result, mode="a", if_sheet_exists="replace") as writer:
            pd.DataFrame(columns=["指數"]).to_excel(writer, sheet_name="前一交易日美股", index=False)

    body = _parse(daily_report.build_report_email(result, SETTINGS, SUGGESTIONS)).get_body(
        preferencelist=("plain",)
    ).get_content()

    assert ("（無法取得美股資料）" if us_sheet else "（無資料）") in body


def test_report_email_builds_suggestions_from_workbook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _reports(tmp_path)
    seen: list[Path] = []
    monkeypatch.setattr(
        daily_report, "build_trade_suggestions",
        lambda path: (seen.append(path), SUGGESTIONS)[1],
    )

    daily_report.build_report_email(result, SETTINGS)

    assert seen == [result.analyze_result]


def test_holiday_email_is_a_short_notice() -> None:
    message = _parse(
        daily_report.build_report_email(DailyResult(D(2026, 10, 30), traded=False), SETTINGS)
    )

    assert message["Subject"] == "台股每日分析 2026-10-30｜今日無交易資料"
    assert "可能是休市日" in message.get_content()
    assert list(message.iter_attachments()) == []


def test_failure_email_includes_error_and_traceback() -> None:
    try:
        raise RuntimeError("login rejected")
    except RuntimeError as error:
        message = daily_report.build_failure_email(D(2026, 10, 30), error, SETTINGS)

    assert message["Subject"] == "台股每日分析 2026-10-30｜執行失敗"
    content = message.get_content()
    assert "執行失敗：login rejected" in content
    assert "Traceback" in content and "RuntimeError: login rejected" in content


def test_send_email_uses_ssl_login(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[tuple[object, ...]] = []

    class FakeSMTP:
        def __init__(self, host: str, port: int, timeout: int) -> None:
            events.append(("connect", host, port, timeout))

        def __enter__(self) -> "FakeSMTP":
            return self

        def __exit__(self, *_: object) -> None:
            events.append(("quit",))

        def login(self, username: str, password: str) -> None:
            events.append(("login", username, password))

        def send_message(self, message: object) -> None:
            events.append(("send", message))

    monkeypatch.setattr(daily_report.smtplib, "SMTP_SSL", FakeSMTP)
    message = daily_report.build_report_email(DailyResult(D(2026, 10, 30), False), SETTINGS)

    daily_report.send_email(message, SETTINGS)

    assert events == [
        ("connect", "smtp.example.com", 465, 60),
        ("login", "me@example.com", "app-password"),
        ("send", message),
        ("quit",),
    ]


def _failing_sends(monkeypatch: pytest.MonkeyPatch, *errors: Exception) -> tuple[list, list]:
    """Make the first sends raise ``errors``; returns the attempts and waits."""
    attempts: list[object] = []
    waits: list[float] = []

    def send(message: object, _settings: object) -> None:
        attempts.append(message)
        if len(attempts) <= len(errors):
            raise errors[len(attempts) - 1]

    monkeypatch.setattr(daily_report, "_send_once", send)
    monkeypatch.setattr(daily_report.time, "sleep", waits.append)
    return attempts, waits


def test_send_email_retries_temporary_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts, waits = _failing_sends(
        monkeypatch,
        TimeoutError("slow"),
        smtplib.SMTPServerDisconnected("gone"),
        smtplib.SMTPRecipientsRefused({"a@example.com": (451, b"later")}),
    )

    daily_report.send_email(email.message.EmailMessage(), SETTINGS)

    assert len(attempts) == 4
    assert waits == list(daily_report.MAIL_RETRY_DELAYS)


def test_send_email_gives_up_after_the_last_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts, _ = _failing_sends(monkeypatch, *[TimeoutError("slow")] * 9)

    with pytest.raises(TimeoutError):
        daily_report.send_email(email.message.EmailMessage(), SETTINGS)

    assert len(attempts) == len(daily_report.MAIL_RETRY_DELAYS) + 1


@pytest.mark.parametrize(
    "error",
    [
        smtplib.SMTPAuthenticationError(535, b"bad password"),
        smtplib.SMTPRecipientsRefused({"a@example.com": (550, b"unknown user")}),
        smtplib.SMTPNotSupportedError("no AUTH"),
    ],
)
def test_send_email_does_not_retry_permanent_failures(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    attempts, waits = _failing_sends(monkeypatch, error)

    with pytest.raises(type(error)):
        daily_report.send_email(email.message.EmailMessage(), SETTINGS)

    assert (len(attempts), waits) == (1, [])


# --- main -------------------------------------------------------------------------

@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[email.message.EmailMessage]:
    messages: list[email.message.EmailMessage] = []
    monkeypatch.setattr(daily_report, "send_email", lambda message, settings: messages.append(message))
    return messages


def test_main_builds_credentials_from_env_and_sends_report(
    monkeypatch: pytest.MonkeyPatch, sent: list
) -> None:
    seen: dict[str, object] = {}

    def fake_run(report_date, stock_list, api_key, api_key_name, skip_download):
        seen.update(
            date=report_date, list=stock_list, name=api_key_name, skip=skip_download,
            key=yaml.safe_load(Path(api_key).read_text(encoding="utf-8")),
        )
        return DailyResult(report_date, traded=False)

    monkeypatch.setattr(daily_report, "run_daily_analysis", fake_run)

    assert daily_report.main(["--date", "2026-10-30"], ENV) == 0
    assert seen == {
        "date": D(2026, 10, 30), "list": Path("etf_200.xlsx"), "name": "DailyReport",
        "skip": False, "key": {"DailyReport": {"api_key": "key", "secret_key": "secret"}},
    }
    assert [message["Subject"] for message in sent] == ["台股每日分析 2026-10-30｜今日無交易資料"]


def test_main_uses_given_key_file_and_gui_default_section(
    monkeypatch: pytest.MonkeyPatch, sent: list
) -> None:
    seen: list[tuple[object, object]] = []
    monkeypatch.setattr(
        daily_report, "run_daily_analysis",
        lambda d, _list, key, name, _skip: (seen.append((key, name)), DailyResult(d, False))[1],
    )

    daily_report.main(["--date", "2026-10-30", "--api-key", "mine.yaml"], ENV)

    assert seen == [(Path("mine.yaml"), "SecondKey")]


def test_main_sends_failure_email_and_exits_1(
    monkeypatch: pytest.MonkeyPatch, sent: list
) -> None:
    def broken(*_args: object) -> DailyResult:
        raise RuntimeError("Shioaji login failed")

    monkeypatch.setattr(daily_report, "run_daily_analysis", broken)

    assert daily_report.main(["--date", "2026-10-30"], ENV) == 1
    assert [message["Subject"] for message in sent] == ["台股每日分析 2026-10-30｜執行失敗"]
    assert "Shioaji login failed" in sent[0].get_content()


def test_main_still_exits_1_when_failure_email_cannot_be_sent(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(daily_report, "run_daily_analysis", lambda *_: 1 / 0)

    def refuse(*_: object) -> None:
        raise OSError("smtp down")

    monkeypatch.setattr(daily_report, "send_email", refuse)

    assert daily_report.main(["--date", "2026-10-30"], ENV) == 1
    assert "Could not send the failure email" in caplog.text


def test_main_fails_fast_without_mail_settings() -> None:
    with pytest.raises(ValueError, match="SMTP_USERNAME"):
        daily_report.main(["--date", "2026-10-30"], {"SHIOAJI_API_KEY": "k"})


def test_main_dry_run_saves_eml_without_smtp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sent: list
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        daily_report, "run_daily_analysis", lambda d, *_: DailyResult(d, traded=False)
    )

    assert daily_report.main(["--date", "2026-10-30", "--dry-run", "--skip-download"], {}) == 0
    saved = email.message_from_bytes(
        (tmp_path / "output" / "2026-10-30_daily_report.eml").read_bytes(), policy=policy.default
    )
    assert saved["Subject"] == "台股每日分析 2026-10-30｜今日無交易資料"
    assert sent == []


# --- GitHub Actions workflow ------------------------------------------------------

def test_daily_workflow_runs_monday_to_thursday_and_sunday_with_catch_ups() -> None:
    workflow = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "daily-report.yml").read_text(encoding="utf-8")
    )
    triggers = workflow.get("on", workflow.get(True))

    assert triggers["schedule"] == [
        {"cron": "17 9 * * 1-4"}, {"cron": "17 11 * * 1-4"}, {"cron": "17 13 * * 1-4"},
        {"cron": "17 1 * * 0"}, {"cron": "17 5 * * 0"}, {"cron": "17 9 * * 0"},
    ]
    assert "workflow_dispatch" in triggers
    steps = workflow["jobs"]["report"]["steps"]
    run_step = next(step for step in steps if "src.daily_report" in step.get("run", ""))
    assert set(run_step["env"]) >= {
        "SHIOAJI_API_KEY", "SHIOAJI_SECRET_KEY", "SMTP_USERNAME", "SMTP_PASSWORD", "MAIL_TO",
    }
    # Scheduled runs skip a day already sent; only the later crons are catch-ups.
    assert run_step["env"]["SCHEDULE"] == "${{ github.event.schedule }}"
    assert '--skip-if-sent' in run_step["run"] and '--catch-up' in run_step["run"]
    assert '""|"17 9 * * 1-4"|"17 1 * * 0") ;;' in run_step["run"]
    assert "--stock-list etf_200.xlsx" in run_step["run"]


def test_daily_workflow_lets_an_external_scheduler_skip_and_catch_up() -> None:
    workflow = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "daily-report.yml").read_text(encoding="utf-8")
    )
    inputs = workflow.get("on", workflow.get(True))["workflow_dispatch"]["inputs"]
    for name in ("skip_if_sent", "catch_up"):
        assert (inputs[name]["type"], inputs[name]["default"]) == ("boolean", False)
    steps = workflow["jobs"]["report"]["steps"]
    run_step = next(step for step in steps if "src.daily_report" in step.get("run", ""))

    assert run_step["env"]["SKIP_IF_SENT"] == "${{ inputs.skip_if_sent }}"
    assert run_step["env"]["CATCH_UP"] == "${{ inputs.catch_up }}"
    assert '[ "$SKIP_IF_SENT" = true ]; then args+=(--skip-if-sent)' in run_step["run"]
    assert '[ "$CATCH_UP" = true ]; then' in run_step["run"]


def test_daily_workflow_backs_up_suggestion_history_to_the_data_branch() -> None:
    workflow = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "daily-report.yml").read_text(encoding="utf-8")
    )
    job = workflow["jobs"]["report"]
    names = [step.get("name") for step in job["steps"]]
    restore = job["steps"][names.index("Restore suggestion history")]
    backup = job["steps"][names.index("Back up suggestion history")]

    assert job["permissions"] == {"contents": "write"}
    assert names.index("Restore price cache") < names.index("Restore suggestion history")
    assert names.index("Restore suggestion history") < names.index("Analyze and email reports")
    assert "python -m src.suggestion_history import suggestion_history.csv" in restore["run"]
    assert backup["if"] == "always()"
    # The current backup is fetched first so the export can refuse to shrink it.
    run = backup["run"]
    assert run.index("git show FETCH_HEAD:suggestion_history.csv") < run.index(
        "python -m src.suggestion_history export suggestion_history.csv"
    )
    assert 'git push origin "$commit:refs/heads/data"' in run


def test_daily_workflow_stock_list_is_committed_not_ignored() -> None:
    assert (ROOT / "etf_200.xlsx").is_file()
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", "--no-index", "etf_200.xlsx"],
        cwd=ROOT, capture_output=True,
    )
    assert ignored.returncode == 1  # 1 = not ignored


# --- Multiple recipients -----------------------------------------------------------

@pytest.mark.parametrize(
    "raw",
    [
        "a@gmail.com, b@yahoo.com.tw",
        "a@gmail.com;b@yahoo.com.tw",
        "a@gmail.com\nb@yahoo.com.tw\n",
        " a@gmail.com ,, ; b@yahoo.com.tw ",
    ],
    ids=["comma", "semicolon", "newline", "messy"],
)
def test_mail_to_accepts_several_recipients(raw: str) -> None:
    settings = MailSettings.from_env({**ENV, "MAIL_TO": raw})
    message = daily_report.build_report_email(DailyResult(D(2026, 10, 30), False), settings)

    assert settings.recipient == "a@gmail.com, b@yahoo.com.tw"
    # smtplib.send_message takes the envelope recipients from the To header.
    assert [address for _, address in email.utils.getaddresses(message.get_all("To", []))] == [
        "a@gmail.com",
        "b@yahoo.com.tw",
    ]


@pytest.mark.parametrize(
    ("raw", "bad"),
    [("a@gmail.com, b-at-yahoo", "b-at-yahoo"), ("a@gmail.com, Bob <b@x.com>", "Bob <b@x.com>")],
)
def test_mail_to_rejects_malformed_addresses(raw: str, bad: str) -> None:
    with pytest.raises(ValueError, match=f"MAIL_TO 收件人格式不正確：{re.escape(bad)}"):
        MailSettings.from_env({**ENV, "MAIL_TO": raw})


def test_failure_email_goes_to_every_recipient() -> None:
    settings = MailSettings.from_env({**ENV, "MAIL_TO": "a@gmail.com; b@yahoo.com.tw"})

    message = daily_report.build_failure_email(D(2026, 10, 30), RuntimeError("x"), settings)

    assert message["To"] == "a@gmail.com, b@yahoo.com.tw"


def test_daily_workflow_saves_price_cache_even_when_run_fails() -> None:
    workflow = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "daily-report.yml").read_text(encoding="utf-8")
    )
    job = workflow["jobs"]["report"]
    steps = {step.get("name"): step for step in job["steps"]}

    assert job["timeout-minutes"] >= 180
    restore, save = steps["Restore price cache"], steps["Save price cache"]
    assert restore["uses"].startswith("actions/cache/restore@")
    assert save["uses"].startswith("actions/cache/save@") and save["if"] == "always()"
    assert restore["with"]["path"] == save["with"]["path"] == ".stock_close_cache.sqlite3"
    assert restore["with"]["key"] == save["with"]["key"]
    names = [step.get("name") for step in job["steps"]]
    assert names.index("Restore price cache") < names.index("Analyze and email reports") < names.index("Save price cache")


def test_report_email_lists_target_prices(tmp_path: Path) -> None:
    suggestions = TradeSuggestions(
        buys=[BuySuggestion("3017", "奇鋐", D(2026, 10, 15), 3000.0, 5, 100.0, 13, 13,
                            142.28, "", target_price=3150.0)],
        sells=[_sell("4958", "臻鼎-KY", D(2026, 10, 15), target=560.5)],
    )

    body = _parse(
        daily_report.build_report_email(_reports(tmp_path), SETTINGS, suggestions)
    ).get_body(preferencelist=("plain",)).get_content()

    assert "｜收盤 3,000｜目標價 3,150.00（+5.00%）｜勝率" in body
    assert "均價 482.79｜買入目標價 560.50｜毛報酬" in body
    assert "目標價" not in daily_report.build_report_email(
        _reports(tmp_path), SETTINGS, SUGGESTIONS
    ).get_body(preferencelist=("plain",)).get_content()


# --- catch-up runs ----------------------------------------------------------------

def _cache() -> Path:
    # conftest points the data folder at the test's tmp_path.
    return daily_report.default_price_cache_path()


def test_report_already_sent_without_a_cache_file(tmp_path: Path) -> None:
    assert not daily_report.report_already_sent(tmp_path / "missing.sqlite3", D(2026, 11, 2))
    assert not (tmp_path / "missing.sqlite3").exists()


def test_record_report_sent_marks_only_that_date(tmp_path: Path) -> None:
    cache = tmp_path / "cache.sqlite3"

    daily_report.record_report_sent(cache, D(2026, 11, 2), datetime.datetime(2026, 11, 2, 17, 20))

    assert daily_report.report_already_sent(cache, D(2026, 11, 2))
    assert not daily_report.report_already_sent(cache, D(2026, 11, 3))


def test_an_email_sent_before_the_session_was_final_does_not_count(tmp_path: Path) -> None:
    # GitHub started the 19:17 catch-up past midnight, which emailed "no data"
    # for a session that had not happened yet.
    cache = tmp_path / "cache.sqlite3"
    daily_report.record_report_sent(cache, D(2026, 11, 4), datetime.datetime(2026, 11, 4, 2, 28))

    assert not daily_report.report_already_sent(cache, D(2026, 11, 4))

    daily_report.record_report_sent(cache, D(2026, 11, 4), datetime.datetime(2026, 11, 4, 14, 30))
    assert daily_report.report_already_sent(cache, D(2026, 11, 4))


@pytest.mark.parametrize(
    ("taipei", "expected"),
    [
        (datetime.datetime(2026, 11, 3, 17, 17), D(2026, 11, 3)),
        (datetime.datetime(2026, 11, 3, 14, 30), D(2026, 11, 3)),
        # Late runs before the session is final belong to the weekday before.
        (datetime.datetime(2026, 11, 4, 2, 28), D(2026, 11, 3)),
        (datetime.datetime(2026, 11, 4, 14, 29), D(2026, 11, 3)),
        # Friday's report waits for Sunday; until then runs belong to Thursday.
        (datetime.datetime(2026, 11, 6, 10, 30), D(2026, 11, 5)),  # Friday
        (datetime.datetime(2026, 11, 6, 17, 17), D(2026, 11, 5)),
        (datetime.datetime(2026, 11, 7, 1, 0), D(2026, 11, 5)),   # Saturday
        (datetime.datetime(2026, 11, 7, 14, 34), D(2026, 11, 5)),
        (datetime.datetime(2026, 11, 8, 0, 0), D(2026, 11, 6)),   # Sunday
        (datetime.datetime(2026, 11, 8, 9, 17), D(2026, 11, 6)),
        (datetime.datetime(2026, 11, 8, 18, 0), D(2026, 11, 6)),  # Sunday
        (datetime.datetime(2026, 11, 9, 1, 0), D(2026, 11, 6)),   # Monday
    ],
)
def test_scheduled_report_date(taipei: datetime.datetime, expected: datetime.date) -> None:
    now = taipei.replace(tzinfo=TAIPEI)

    assert daily_report.scheduled_report_date(now) == expected


def test_main_skip_if_sent_reports_the_scheduled_date(
    monkeypatch: pytest.MonkeyPatch, sent: list
) -> None:
    monkeypatch.setattr(daily_report, "scheduled_report_date", lambda: D(2026, 11, 3))
    monkeypatch.setattr(daily_report, "taipei_today", lambda: pytest.fail("used today"))
    ran: list[datetime.date] = []
    monkeypatch.setattr(
        daily_report, "run_daily_analysis", lambda d, *_: ran.append(d) or DailyResult(d, False)
    )

    assert daily_report.main(["--skip-if-sent"], ENV) == 0

    assert ran == [D(2026, 11, 3)]


def test_main_records_the_sent_email(monkeypatch: pytest.MonkeyPatch, sent: list) -> None:
    monkeypatch.setattr(daily_report, "run_daily_analysis", lambda d, *_: DailyResult(d, False))

    assert daily_report.main(["--date", "2026-11-02"], ENV) == 0

    assert daily_report.report_already_sent(_cache(), D(2026, 11, 2))


def test_quotes_may_be_late_until_1700_of_the_report_date() -> None:
    def late(*now: int) -> bool:
        return daily_report.quotes_may_be_late(
            D(2026, 12, 11), datetime.datetime(*now, tzinfo=TAIPEI)  # type: ignore[misc]
        )

    assert late(2026, 12, 11, 14, 36)
    assert not late(2026, 12, 11, 17, 0)
    assert not late(2026, 12, 12, 10, 29)


def test_main_leaves_a_day_without_published_quotes_to_a_later_run(
    monkeypatch: pytest.MonkeyPatch, sent: list
) -> None:
    # 2026-12-11: a delayed run started at 14:36, found no quotes yet, and its
    # holiday notice made every later run skip the day.
    day = D(2026, 12, 11)
    args = ["--date", day.isoformat(), "--skip-if-sent"]
    monkeypatch.setattr(daily_report, "run_daily_analysis", lambda d, *_: DailyResult(d, False))
    monkeypatch.setattr(
        daily_report, "taipei_now", lambda *_: datetime.datetime(2026, 12, 11, 14, 36)
    )

    assert daily_report.main(args, ENV) == 0
    assert sent == []
    assert not daily_report.report_already_sent(_cache(), day)

    monkeypatch.setattr(
        daily_report, "taipei_now", lambda *_: datetime.datetime(2026, 12, 11, 17, 20)
    )
    assert daily_report.main(args, ENV) == 0
    assert len(sent) == 1
    assert daily_report.report_already_sent(_cache(), day)


def test_main_manual_run_without_published_quotes_emails_but_does_not_record(
    monkeypatch: pytest.MonkeyPatch, sent: list
) -> None:
    day = D(2026, 12, 11)
    monkeypatch.setattr(daily_report, "run_daily_analysis", lambda d, *_: DailyResult(d, False))
    monkeypatch.setattr(
        daily_report, "taipei_now", lambda *_: datetime.datetime(2026, 12, 11, 14, 36)
    )

    assert daily_report.main(["--date", day.isoformat()], ENV) == 0

    assert len(sent) == 1
    assert not daily_report.report_already_sent(_cache(), day)


def test_main_skip_if_sent_exits_without_running_or_emailing(
    monkeypatch: pytest.MonkeyPatch, sent: list
) -> None:
    daily_report.record_report_sent(_cache(), D(2026, 11, 2), datetime.datetime(2026, 11, 2, 17, 20))
    monkeypatch.setattr(daily_report, "run_daily_analysis", lambda *_: pytest.fail("ran again"))

    assert daily_report.main(["--date", "2026-11-02", "--skip-if-sent"], ENV) == 0
    assert sent == []


def test_main_skip_if_sent_runs_when_the_day_was_missed(
    monkeypatch: pytest.MonkeyPatch, sent: list
) -> None:
    daily_report.record_report_sent(_cache(), D(2026, 10, 30), datetime.datetime(2026, 10, 30, 17, 20))
    monkeypatch.setattr(daily_report, "run_daily_analysis", lambda d, *_: DailyResult(d, False))

    assert daily_report.main(["--date", "2026-11-02", "--skip-if-sent", "--catch-up"], ENV) == 0

    assert len(sent) == 1
    assert sent[0].get_content().startswith(daily_report.CATCH_UP_NOTE)
    assert daily_report.report_already_sent(_cache(), D(2026, 11, 2))


def test_main_without_catch_up_has_no_note(monkeypatch: pytest.MonkeyPatch, sent: list) -> None:
    monkeypatch.setattr(daily_report, "run_daily_analysis", lambda d, *_: DailyResult(d, False))

    daily_report.main(["--date", "2026-11-02"], ENV)

    assert daily_report.CATCH_UP_NOTE not in sent[0].get_content()


def test_main_does_not_record_a_failed_run(monkeypatch: pytest.MonkeyPatch, sent: list) -> None:
    # A catch-up should retry a day whose run failed.
    monkeypatch.setattr(daily_report, "run_daily_analysis", lambda *_: 1 / 0)

    assert daily_report.main(["--date", "2026-11-02"], ENV) == 1

    assert not daily_report.report_already_sent(_cache(), D(2026, 11, 2))


def test_main_dry_run_does_not_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sent: list
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(daily_report, "run_daily_analysis", lambda d, *_: DailyResult(d, False))

    daily_report.main(["--date", "2026-11-02", "--dry-run", "--skip-download"], {})

    assert not daily_report.report_already_sent(_cache(), D(2026, 11, 2))


def test_report_email_with_note_opens_the_body(tmp_path: Path) -> None:
    message = daily_report.build_report_email(
        DailyResult(D(2026, 11, 2), traded=False), SETTINGS, note="（補跑）"
    )

    assert message.get_content().startswith("（補跑）\n\n2026-11-02 沒有取得")
