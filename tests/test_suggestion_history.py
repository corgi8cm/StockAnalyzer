import datetime
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from src import suggestion_history
from src.suggestion_history import (
    BACKUP_COLUMNS,
    BUY,
    SELL,
    BackupError,
    HorizonStats,
    export_suggestions,
    import_suggestions,
    load_suggestion_tracking,
    record_suggestions,
)
from src.suggestions import BuySuggestion, SellSuggestion, TradeSuggestions

D = datetime.date
# Seven sessions; 11-07 and 11-08 are a weekend.
SESSIONS = [D(2026, 11, d) for d in (2, 3, 4, 5, 6, 9, 10)]


def _buy(code: str, target: float | None = None) -> BuySuggestion:
    return BuySuggestion(
        code=code, name=f"name-{code}", signal_date=D(2026, 11, 2), close_price=100.0,
        buy_count=1, win_rate=80.0, closed_trades=5, wins=4, cumulative_net_return=10.0,
        strategies="Top Pullback", target_price=target,
    )


def _sell(code: str) -> SellSuggestion:
    return SellSuggestion(
        code=code, name=f"name-{code}", sell_date=D(2026, 11, 2), sell_price=100.0,
        buy_count=1, buy_start_date=D(2026, 10, 1), buy_end_date=D(2026, 10, 1),
        average_buy_price=90.0, gross_return_percent=11.1, strategies="Top Pullback",
    )


def _cache(path: Path, quotes: dict[str, list[tuple[float, float]]]) -> Path:
    """A price cache whose ``code`` has ``(high, close)`` on each of SESSIONS."""
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            "CREATE TABLE daily_quote_sessions (trade_date TEXT PRIMARY KEY, row_count INTEGER)"
        )
        connection.execute(
            "CREATE TABLE daily_quotes (trade_date TEXT, code TEXT, open REAL, high REAL, "
            "low REAL, close REAL, volume REAL, PRIMARY KEY (trade_date, code))"
        )
        connection.executemany(
            "INSERT INTO daily_quote_sessions VALUES (?, ?)",
            [(session.isoformat(), 1000) for session in SESSIONS]
            # A holiday is cached with no rows and is not a session.
            + [(D(2026, 11, 11).isoformat(), 0)],
        )
        connection.executemany(
            "INSERT INTO daily_quotes VALUES (?, ?, 0, ?, 0, ?, 0)",
            [
                (session.isoformat(), code, high, close)
                for code, bars in quotes.items()
                for session, (high, close) in zip(SESSIONS, bars)
            ],
        )
    return path


def _stats(tracking, side: str, sessions: int) -> HorizonStats:
    return next(s for s in tracking.horizons if s.side == side and s.sessions == sessions)


def test_load_without_a_cache_file(tmp_path: Path) -> None:
    assert load_suggestion_tracking(tmp_path / "missing.sqlite3", D(2026, 11, 10)) is None


def test_load_without_daily_quotes(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite3"
    record_suggestions(path, D(2026, 11, 2), TradeSuggestions([_buy("2330")], []))

    assert load_suggestion_tracking(path, D(2026, 11, 10)) is None


def test_load_before_anything_was_recorded(tmp_path: Path) -> None:
    tracking = load_suggestion_tracking(_cache(tmp_path / "c.sqlite3", {}), D(2026, 11, 10))

    assert tracking is not None
    assert (tracking.recorded_days, tracking.horizons, tracking.days) == (0, [], [])


def test_record_replaces_the_same_days_rows(tmp_path: Path) -> None:
    path = _cache(tmp_path / "c.sqlite3", {})
    record_suggestions(path, D(2026, 11, 2), TradeSuggestions([_buy("2330"), _buy("2317")], []))
    record_suggestions(path, D(2026, 11, 2), TradeSuggestions([_buy("2454")], [_sell("2330")]))
    record_suggestions(path, D(2026, 11, 3), TradeSuggestions([_buy("2330")], []))

    with closing(sqlite3.connect(path)) as connection:
        rows = connection.execute(
            "SELECT report_date, side, code, name FROM suggestion_history ORDER BY 1, 2, 3"
        ).fetchall()
    assert rows == [
        ("2026-11-02", BUY, "2454", "name-2454"),
        ("2026-11-02", SELL, "2330", "name-2330"),
        ("2026-11-03", BUY, "2330", "name-2330"),
    ]


def test_returns_target_hits_and_favorable_moves_after_n_sessions(tmp_path: Path) -> None:
    path = _cache(tmp_path / "c.sqlite3", {
        # Rises 10% after 5 sessions; the 11-04 high reaches the 108 target.
        "2330": [(100, 100), (102, 101), (108, 104), (105, 103), (106, 105), (111, 110), (0, 0)],
        # Falls 5%; never reaches its 150 target.
        "2317": [(100, 100), (99, 98), (98, 97), (97, 96), (96, 95), (96, 95), (0, 0)],
        # Sold, then fell 20%.
        "2454": [(100, 100), (95, 90), (90, 85), (85, 82), (82, 81), (81, 80), (0, 0)],
    })
    record_suggestions(
        path, D(2026, 11, 2),
        TradeSuggestions([_buy("2330", 108.0), _buy("2317", 150.0)], [_sell("2454")]),
    )

    tracking = load_suggestion_tracking(path, D(2026, 11, 10), horizons=(5, 20))

    assert tracking is not None and tracking.recorded_days == 1
    buys = _stats(tracking, BUY, 5)
    assert (buys.samples, buys.favorable, buys.target_samples, buys.target_hits) == (2, 1, 2, 1)
    assert buys.average_return == pytest.approx((10 - 5) / 2)
    sells = _stats(tracking, SELL, 5)
    assert (sells.samples, sells.favorable, sells.average_return) == (1, 1, pytest.approx(-20))
    # 20 sessions have not passed yet.
    assert _stats(tracking, BUY, 20).samples == 0
    assert _stats(tracking, BUY, 20).average_return is None

    [day] = tracking.days
    assert (day.report_date, day.buys, day.sells) == (D(2026, 11, 2), 2, 1)
    assert day.buy_returns == {5: pytest.approx(2.5), 20: None}
    assert day.sell_returns == {5: pytest.approx(-20), 20: None}


def test_horizon_needs_n_later_sessions(tmp_path: Path) -> None:
    path = _cache(tmp_path / "c.sqlite3", {"2330": [(100, 100)] * 7})
    record_suggestions(path, D(2026, 11, 3), TradeSuggestions([_buy("2330")], []))

    # 11-03 has five later sessions only by 11-10.
    assert _stats(load_suggestion_tracking(path, D(2026, 11, 9)), BUY, 5).samples == 0
    assert _stats(load_suggestion_tracking(path, D(2026, 11, 10)), BUY, 5).samples == 1


def test_ignores_the_end_dates_own_suggestions(tmp_path: Path) -> None:
    path = _cache(tmp_path / "c.sqlite3", {"2330": [(100, 100)] * 7})
    record_suggestions(path, D(2026, 11, 10), TradeSuggestions([_buy("2330")], []))

    assert load_suggestion_tracking(path, D(2026, 11, 10)).recorded_days == 0


def test_skips_stocks_and_days_without_quotes(tmp_path: Path) -> None:
    path = _cache(tmp_path / "c.sqlite3", {"2330": [(100, 100)] * 7})
    record_suggestions(path, D(2026, 11, 2), TradeSuggestions([_buy("2330"), _buy("9999")], []))
    # Recorded on a day the cache has no session for.
    record_suggestions(path, D(2026, 11, 1), TradeSuggestions([_buy("2330")], []))

    tracking = load_suggestion_tracking(path, D(2026, 11, 10), horizons=(5,))

    assert _stats(tracking, BUY, 5).samples == 1
    assert [day.report_date for day in tracking.days] == [D(2026, 11, 2), D(2026, 11, 1)]
    assert tracking.days[1].buy_returns == {5: None}


def test_lists_recent_days_newest_first(tmp_path: Path) -> None:
    path = _cache(tmp_path / "c.sqlite3", {"2330": [(100, 100)] * 7})
    for session in SESSIONS[:4]:
        record_suggestions(path, session, TradeSuggestions([_buy("2330")], []))

    tracking = load_suggestion_tracking(path, D(2026, 11, 10), recent_days=2)

    assert tracking.recorded_days == 4
    assert [day.report_date for day in tracking.days] == [D(2026, 11, 5), D(2026, 11, 4)]


# --- backup -----------------------------------------------------------------------

def _days(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as connection:
        return [row[0] for row in connection.execute(
            "SELECT DISTINCT report_date FROM suggestion_history ORDER BY 1"
        )]


def test_export_then_import_restores_a_lost_cache(tmp_path: Path) -> None:
    cache, backup = tmp_path / "c.sqlite3", tmp_path / "backup.csv"
    record_suggestions(cache, D(2026, 11, 2), TradeSuggestions([_buy("2330", 108.5)], [_sell("2454")]))
    record_suggestions(cache, D(2026, 11, 3), TradeSuggestions([_buy("2317")], []))

    assert export_suggestions(cache, backup) == 3
    restored = tmp_path / "restored.sqlite3"
    assert import_suggestions(restored, backup) == 2

    with closing(sqlite3.connect(restored)) as connection:
        rows = connection.execute(
            "SELECT report_date, side, code, name, target_price FROM suggestion_history ORDER BY 1, 2"
        ).fetchall()
    assert rows == [
        ("2026-11-02", BUY, "2330", "name-2330", 108.5),
        ("2026-11-02", SELL, "2454", "name-2454", None),
        ("2026-11-03", BUY, "2317", "name-2317", None),
    ]
    assert backup.read_text(encoding="utf-8").splitlines()[0] == ",".join(BACKUP_COLUMNS)


def test_import_keeps_the_days_the_cache_already_has(tmp_path: Path) -> None:
    cache, backup = tmp_path / "c.sqlite3", tmp_path / "backup.csv"
    record_suggestions(cache, D(2026, 11, 2), TradeSuggestions([_buy("2330")], []))
    record_suggestions(cache, D(2026, 11, 3), TradeSuggestions([_buy("2317")], []))
    export_suggestions(cache, backup)
    # A re-run replaced 11-03 after the backup was taken.
    record_suggestions(cache, D(2026, 11, 3), TradeSuggestions([_buy("2454")], []))

    assert import_suggestions(cache, backup) == 0

    with closing(sqlite3.connect(cache)) as connection:
        codes = connection.execute(
            "SELECT code FROM suggestion_history WHERE report_date = '2026-11-03'"
        ).fetchall()
    assert codes == [("2454",)]


def test_import_without_a_backup(tmp_path: Path) -> None:
    assert import_suggestions(tmp_path / "c.sqlite3", tmp_path / "missing.csv") == 0
    assert not (tmp_path / "c.sqlite3").exists()


def test_export_refuses_to_drop_backed_up_days(tmp_path: Path) -> None:
    cache, backup = tmp_path / "c.sqlite3", tmp_path / "backup.csv"
    record_suggestions(cache, D(2026, 11, 2), TradeSuggestions([_buy("2330")], []))
    export_suggestions(cache, backup)
    before = backup.read_text(encoding="utf-8")
    # The Actions cache was dropped and the restore did not run.
    fresh = tmp_path / "fresh.sqlite3"
    record_suggestions(fresh, D(2026, 11, 3), TradeSuggestions([_buy("2317")], []))

    with pytest.raises(BackupError, match="2026-11-02"):
        export_suggestions(fresh, backup)
    assert backup.read_text(encoding="utf-8") == before


def test_export_without_a_cache_writes_only_the_header(tmp_path: Path) -> None:
    backup = tmp_path / "backup.csv"

    assert export_suggestions(tmp_path / "missing.sqlite3", backup) == 0
    assert backup.read_text(encoding="utf-8") == ",".join(BACKUP_COLUMNS) + "\n"


def test_cli_backs_up_and_restores_the_default_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "c.sqlite3"
    monkeypatch.setattr("src.retriever.default_price_cache_path", lambda: cache)
    record_suggestions(cache, D(2026, 11, 2), TradeSuggestions([_buy("2330")], []))
    backup = tmp_path / "backup.csv"

    assert suggestion_history.main(["export", str(backup)]) == 0
    cache.unlink()
    assert suggestion_history.main(["import", str(backup)]) == 0
    assert _days(cache) == ["2026-11-02"]

    record_suggestions(cache, D(2026, 11, 3), TradeSuggestions([_buy("2330")], []))
    suggestion_history.main(["export", str(backup)])
    cache.unlink()
    record_suggestions(cache, D(2026, 11, 4), TradeSuggestions([_buy("2330")], []))
    assert suggestion_history.main(["export", str(backup)]) == 1


def test_a_split_after_the_suggestion_is_not_a_fall(tmp_path: Path) -> None:
    # 10-for-1 split on 11-05; the price then rises 10% and its high hits 108.
    path = _cache(tmp_path / "c.sqlite3", {
        "5904": [(100, 100), (100, 100), (100, 100), (10.9, 10), (10, 10), (11, 11), (0, 0)],
    })
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            "CREATE TABLE price_adjustments (source TEXT, code TEXT, ex_date TEXT, factor REAL)"
        )
        connection.execute(
            "INSERT INTO price_adjustments VALUES ('tpex_par_value', '5904', '2026-11-05', 0.1)"
        )
    record_suggestions(path, D(2026, 11, 2), TradeSuggestions([_buy("5904", 108.0)], []))

    stats = _stats(load_suggestion_tracking(path, D(2026, 11, 10), horizons=(5,)), BUY, 5)

    assert stats.average_return == pytest.approx(10)
    assert (stats.target_hits, stats.target_samples) == (1, 1)
