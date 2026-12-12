import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import shioaji as sj

from src import trading
from src.models import TradeSignal
from src.trading import (
    OrderRecommendation,
    OrderSession,
    build_order_recommendations,
    connect_order_session,
    stock_order_fields,
    submit_stock_limit_order,
)
from tests.conftest import fake_contracts


@pytest.fixture(autouse=True)
def stock_order(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Stand-in for ``sj.StockOrder``; the fake accounts are not real ones."""
    factory = Mock(return_value="order")
    monkeypatch.setattr(trading.sj, "StockOrder", factory)
    return factory



def test_build_order_recommendations_uses_min_buy_and_max_sell_prices() -> None:
    signals = [
        TradeSignal("2330", "TSMC", "BUY", "2026-10-15", 120, 0),
        TradeSignal("2330", "TSMC", "BUY", "2026-10-13", 110, 9),
        TradeSignal("2330", "TSMC", "BUY", "2026-10-10", 100, 20),
        TradeSignal("2317", "Hon Hai", "SELL", "2026-10-15", 200, 0),
        TradeSignal("2317", "Hon Hai", "SELL", "2026-10-13", 210, -5),
        TradeSignal("2317", "Hon Hai", "SELL", "2026-10-10", 205, -2.5),
    ]

    assert build_order_recommendations(signals) == [
        OrderRecommendation("2330", "TSMC", "BUY", 100, 3),
        OrderRecommendation("2317", "Hon Hai", "SELL", 210, 3),
    ]


@pytest.mark.parametrize(
    ("code", "price", "buy", "sell"),
    [
        ("2330", 1004.2871, 1000, 1005),
        ("2330", 1005, 1005, 1005),
        ("2454", 567.3, 567, 568),
        ("2317", 210.6, 210.5, 211),
        ("2603", 66.3997, 66.3, 66.4),
        ("1101", 23.2517, 23.25, 23.3),
        ("2911", 7.2345, 7.23, 7.24),
        ("0056", 36.4821, 36.48, 36.49),
        ("0050", 71.234, 71.2, 71.25),
        ("1101", 0.001, 0.01, 0.01),
    ],
)
def test_order_prices_are_on_the_exchange_price_steps(
    code: str, price: float, buy: float, sell: float
) -> None:
    """Closes adjusted for dividends are usually between two steps."""
    for action, expected in (("BUY", buy), ("SELL", sell)):
        (order,) = build_order_recommendations(
            [TradeSignal(code, "x", action, "2026-10-15", price, 0)]
        )
        assert order.price == expected


def test_build_order_recommendations_rejects_mixed_directions() -> None:
    signals = [
        TradeSignal("2330", "TSMC", "BUY", "2026-10-15", 100, 0),
        TradeSignal("2330", "TSMC", "SELL", "2026-10-14", 105, 4.76),
    ]

    with pytest.raises(ValueError, match="方向不一致"):
        build_order_recommendations(signals)


def test_build_order_recommendations_groups_stock_name_changes_by_code() -> None:
    signals = [
        TradeSignal("2330", "TSMC", "BUY", "2026-10-13", 110, 0),
        TradeSignal("2330", "台積電", "BUY", "2026-10-15", 100, 9),
    ]

    assert build_order_recommendations(signals) == [
        OrderRecommendation("2330", "台積電", "BUY", 100, 2),
    ]


def test_connect_order_session_uses_simulation_and_filters_stock_accounts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stock_account = SimpleNamespace(
        account_type=SimpleNamespace(name="Stock", value="S")
    )
    future_account = SimpleNamespace(
        account_type=SimpleNamespace(name="Future", value="F")
    )
    api = Mock()
    api.list_accounts.return_value = [stock_account, future_account]
    manager = Mock()
    manager.login.return_value = api
    monkeypatch.setattr("src.trading.ApiManager", lambda: manager)

    session = connect_order_session(
        "api.yaml",
        "SecondKey",
        simulation=True,
    )

    manager.login.assert_called_once_with(
        Path("api.yaml"),
        "SecondKey",
        simulation=True,
    )
    api.activate_ca.assert_not_called()
    assert session.accounts == [stock_account]
    assert session.simulation is True


def test_connect_order_session_activates_ca_for_live_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    account = SimpleNamespace(
        account_type=SimpleNamespace(name="Stock", value="S")
    )
    api = Mock()
    api.list_accounts.return_value = [account]
    manager = Mock()
    manager.login.return_value = api
    monkeypatch.setattr("src.trading.ApiManager", lambda: manager)

    session = connect_order_session(
        "api.yaml",
        "SecondKey",
        simulation=False,
        ca_path="certificate.pfx",
        ca_password="not-logged",
        person_id="A123456789",
    )

    api.activate_ca.assert_called_once_with(
        "certificate.pfx",
        "not-logged",
        person_id="A123456789",
    )
    assert session.accounts == [account]


def test_connect_order_session_requires_ca_before_live_login(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager_factory = Mock()
    monkeypatch.setattr("src.trading.ApiManager", manager_factory)

    with pytest.raises(ValueError, match="CA 憑證檔"):
        connect_order_session("api.yaml", "SecondKey", simulation=False)

    manager_factory.assert_not_called()


@pytest.mark.parametrize("order_lot", ["Common", "IntradayOdd"])
def test_submit_stock_limit_order_uses_selected_account_and_rod(
    order_lot: str, stock_order: Mock
) -> None:
    account = SimpleNamespace(
        account_type=SimpleNamespace(name="Stock", value="S")
    )
    contract = object()
    order = object()
    stock_order.return_value = order
    result = object()
    api = SimpleNamespace(
        contracts=fake_contracts({"2330": contract}),
        place_order=Mock(return_value=result),
    )
    session = OrderSession(
        api_manager=Mock(),
        api=api,
        accounts=[account],
        simulation=True,
    )
    recommendation = OrderRecommendation("2330", "TSMC", "BUY", 100.5, 2)

    response = submit_stock_limit_order(
        session,
        account,
        recommendation,
        quantity=3,
        order_lot=order_lot,
    )

    assert response is result
    stock_order.assert_called_once_with(
        action=sj.Action.Buy,
        price=100.5,
        quantity=3,
        price_type=sj.StockPriceType.LMT,
        time_in_force=sj.TimeInForce.ROD,
        order_lot=(
            sj.StockOrderLot.Common
            if order_lot == "Common"
            else sj.StockOrderLot.IntradayOdd
        ),
        order_cond=sj.StockOrderCond.Cash,
        account=account,
    )
    api.place_order.assert_called_once_with(contract, order)


def test_submit_stock_limit_order_rejects_invalid_account_and_quantity() -> None:
    account = SimpleNamespace(
        account_type=SimpleNamespace(name="Stock", value="S")
    )
    session = OrderSession(
        api_manager=Mock(),
        api=Mock(),
        accounts=[account],
        simulation=True,
    )

    recommendation = OrderRecommendation("2330", "TSMC", "BUY", 100, 1)

    with pytest.raises(ValueError, match="數量必須大於 0"):
        submit_stock_limit_order(session, account, recommendation, 0, "Common")

    with pytest.raises(ValueError, match="不屬於"):
        submit_stock_limit_order(
            session,
            object(),
            recommendation,
            1,
            "Common",
        )


def test_account_filter_supports_account_type_value_without_name() -> None:
    from src.trading import _is_stock_account

    stock_account = SimpleNamespace(
        account_type=SimpleNamespace(value="S")
    )
    future_account = SimpleNamespace(
        account_type=SimpleNamespace(value="F")
    )

    assert _is_stock_account(stock_account)
    assert not _is_stock_account(future_account)


def _order_session(contract: object, place_order: Mock | None = None) -> tuple[OrderSession, object]:
    account = SimpleNamespace(
        account_type=SimpleNamespace(name="Stock", value="S"),
        broker_id="9A95",
        account_id="1234567",
    )
    api = SimpleNamespace(
        contracts=fake_contracts({"2330": contract}),
        place_order=place_order or Mock(return_value="trade"),
    )
    return (
        OrderSession(api_manager=Mock(), api=api, accounts=[account], simulation=True),
        account,
    )


def _audit_records(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("price", [90.0, 100.0, 110.0])
def test_submit_order_accepts_prices_within_daily_limits(price: float) -> None:
    contract = SimpleNamespace(limit_down=90.0, limit_up=110.0)
    session, account = _order_session(contract)

    submit_stock_limit_order(
        session, account, OrderRecommendation("2330", "TSMC", "BUY", price, 1), 1, "Common"
    )

    session.api.place_order.assert_called_once()


@pytest.mark.parametrize("price", [89.9, 110.5])
def test_submit_order_rejects_prices_outside_daily_limits(
    price: float,
    _isolate_order_audit_log: Path,
) -> None:
    contract = SimpleNamespace(limit_down=90.0, limit_up=110.0)
    session, account = _order_session(contract)

    with pytest.raises(ValueError, match="超出 2330 今日漲跌停範圍 90～110"):
        submit_stock_limit_order(
            session,
            account,
            OrderRecommendation("2330", "TSMC", "SELL", price, 1),
            1,
            "Common",
        )

    session.api.place_order.assert_not_called()
    (record,) = _audit_records(_isolate_order_audit_log)
    assert record["event"] == "rejected"
    assert record["price"] == price
    assert "漲跌停" in record["error"]


@pytest.mark.parametrize(
    "contract",
    [object(), SimpleNamespace(limit_down=0, limit_up=0), SimpleNamespace(limit_down=None, limit_up=None)],
    ids=["no-limits", "zero-limits", "none-limits"],
)
def test_submit_order_skips_limit_check_without_valid_limits(contract: object) -> None:
    session, account = _order_session(contract)

    submit_stock_limit_order(
        session, account, OrderRecommendation("2330", "TSMC", "BUY", 1000, 1), 1, "Common"
    )

    session.api.place_order.assert_called_once()


def test_submit_order_rejects_unknown_contract() -> None:
    session, account = _order_session(None)

    with pytest.raises(ValueError, match="找不到股票 2330 的商品合約"):
        submit_stock_limit_order(
            session, account, OrderRecommendation("2330", "TSMC", "BUY", 100, 1), 1, "Common"
        )


def test_submit_order_audits_request_and_submission(_isolate_order_audit_log: Path) -> None:
    trade = SimpleNamespace(
        status=SimpleNamespace(id="abc123", status=SimpleNamespace(value="PreSubmitted"))
    )
    session, account = _order_session(object(), Mock(return_value=trade))

    result = submit_stock_limit_order(
        session, account, OrderRecommendation("2330", "TSMC", "BUY", 100.5, 2), 3, "IntradayOdd"
    )

    assert result is trade
    requested, submitted = _audit_records(_isolate_order_audit_log)
    assert requested["event"] == "requested"
    assert submitted["event"] == "submitted"
    assert submitted["order_id"] == "abc123"
    assert submitted["status"] == "PreSubmitted"
    for record in (requested, submitted):
        assert record["code"] == "2330"
        assert record["action"] == "BUY"
        assert record["price"] == 100.5
        assert record["quantity"] == 3
        assert record["order_lot"] == "IntradayOdd"
        assert record["simulation"] is True
        assert record["account_id"] == "1234567"


def test_submit_order_audits_broker_failure_and_reraises(
    _isolate_order_audit_log: Path,
) -> None:
    session, account = _order_session(object(), Mock(side_effect=RuntimeError("timeout")))

    with pytest.raises(RuntimeError, match="timeout"):
        submit_stock_limit_order(
            session, account, OrderRecommendation("2330", "TSMC", "BUY", 100, 1), 1, "Common"
        )

    events = [record["event"] for record in _audit_records(_isolate_order_audit_log)]
    assert events == ["requested", "failed"]


def test_submit_order_is_not_sent_when_audit_log_cannot_be_written(
    tmp_path: Path,
) -> None:
    session, account = _order_session(object())
    blocked = tmp_path / "blocked"
    blocked.write_text("not a directory", encoding="utf-8")

    with pytest.raises(OSError):
        submit_stock_limit_order(
            session,
            account,
            OrderRecommendation("2330", "TSMC", "BUY", 100, 1),
            1,
            "Common",
            audit_path=blocked / "audit.jsonl",
        )

    session.api.place_order.assert_not_called()


def test_submit_order_returns_trade_even_if_result_audit_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session, account = _order_session(object())
    writes: list[str] = []

    def write(path: Path, record: dict[str, object]) -> None:
        writes.append(str(record["event"]))
        if record["event"] == "submitted":
            raise OSError("disk full")

    monkeypatch.setattr("src.trading._write_order_audit", write)

    result = submit_stock_limit_order(
        session, account, OrderRecommendation("2330", "TSMC", "BUY", 100, 1), 1, "Common"
    )

    assert result == "trade"
    assert writes == ["requested", "submitted"]


@pytest.mark.parametrize(
    ("action", "order_lot"), [("BUY", "Common"), ("SELL", "IntradayOdd")]
)
def test_stock_order_fields_build_a_real_shioaji_stock_order(
    action: str, order_lot: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.undo()
    import warnings

    fields = stock_order_fields(
        OrderRecommendation("2330", "TSMC", action, 100.5, 2), 3, order_lot
    )
    with warnings.catch_warnings():
        # Deprecated Shioaji APIs must not be used.
        warnings.simplefilter("error", DeprecationWarning)
        order = sj.StockOrder(**fields)

    assert order.action == (sj.Action.Buy if action == "BUY" else sj.Action.Sell)
    assert order.price == 100.5
    assert order.quantity == 3
    assert order.price_type == sj.StockPriceType.LMT
    assert order.time_in_force == sj.TimeInForce.ROD
    assert order.order_lot == getattr(sj.StockOrderLot, order_lot)
    assert order.order_cond == sj.StockOrderCond.Cash


@pytest.mark.parametrize(
    ("signals", "message"),
    [
        ([TradeSignal("2330", "TSMC", "HOLD", "2026-10-15", 100, 0)], "未知的買賣訊號"),
        ([TradeSignal("2330", "TSMC", "BUY", "2026-10-15", float("nan"), 0)], "收盤價無效"),
        ([TradeSignal("2330", "TSMC", "SELL", "2026-10-15", 0, 0)], "收盤價無效"),
    ],
)
def test_build_order_recommendations_rejects_bad_signals(
    signals: list[TradeSignal], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        build_order_recommendations(signals)


@pytest.mark.parametrize("logout_fails", [False, True])
def test_connect_order_session_logs_out_when_setup_fails(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    logout_fails: bool,
) -> None:
    api = Mock()
    api.list_accounts.return_value = [
        SimpleNamespace(account_type=SimpleNamespace(name="Future", value="F"))
    ]
    manager = Mock()
    manager.login.return_value = api
    if logout_fails:
        manager.logout.side_effect = RuntimeError("network down")
    monkeypatch.setattr("src.trading.ApiManager", lambda: manager)

    with pytest.raises(RuntimeError, match="找不到可用的證券帳戶"):
        connect_order_session("api.yaml", "SecondKey", simulation=True)

    manager.logout.assert_called_once_with()
    assert ("Failed to log out" in caplog.text) is logout_fails


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"account": "future"}, "僅允許使用證券帳戶"),
        ({"price": float("inf")}, "建議委託價格無效"),
        ({"price": -1.0}, "建議委託價格無效"),
        ({"order_lot": "Odd"}, "不支援的委託單位"),
        ({"action": "HOLD"}, "不支援的買賣方向"),
    ],
)
def test_submit_order_validation_rejects_and_audits(
    change: dict[str, object],
    message: str,
    _isolate_order_audit_log: Path,
) -> None:
    session, account = _order_session(object())
    if change.get("account") == "future":
        account = SimpleNamespace(account_type=SimpleNamespace(name="Future", value="F"))
        session.accounts.append(account)
    recommendation = OrderRecommendation(
        "2330",
        "TSMC",
        str(change.get("action", "BUY")),
        float(change.get("price", 100.0)),  # type: ignore[arg-type]
        1,
    )

    with pytest.raises(ValueError, match=message):
        submit_stock_limit_order(
            session, account, recommendation, 1, str(change.get("order_lot", "Common"))
        )

    session.api.place_order.assert_not_called()
    assert [record["event"] for record in _audit_records(_isolate_order_audit_log)] == [
        "rejected"
    ]


def test_broker_failure_is_reraised_even_if_its_audit_fails(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    session, account = _order_session(object(), Mock(side_effect=RuntimeError("timeout")))

    def write(path: Path, record: dict[str, object]) -> None:
        if record["event"] == "failed":
            raise OSError("disk full")

    monkeypatch.setattr("src.trading._write_order_audit", write)

    with pytest.raises(RuntimeError, match="timeout"):
        submit_stock_limit_order(
            session, account, OrderRecommendation("2330", "TSMC", "BUY", 100, 1), 1, "Common"
        )

    assert "Failed to record order failure" in caplog.text
