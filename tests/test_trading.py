import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import shioaji as sj
from shioaji import constant as sj_constant

from src.models import TradeSignal
from src.trading import (
    OrderRecommendation,
    OrderSession,
    build_order_recommendations,
    connect_order_session,
    submit_stock_limit_order,
)


def _enum(name: str) -> object:
    """Return an order enum class from whichever module this Shioaji provides."""
    return getattr(sj, name, None) or getattr(sj_constant, name)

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
    order_lot: str,
) -> None:
    account = SimpleNamespace(
        account_type=SimpleNamespace(name="Stock", value="S")
    )
    contract = object()
    order = object()
    result = object()
    api = SimpleNamespace(
        Contracts=SimpleNamespace(Stocks={"2330": contract}),
        Order=Mock(return_value=order),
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
    api.Order.assert_called_once_with(
        action=_enum("Action").Buy,
        price=100.5,
        quantity=3,
        price_type=_enum("StockPriceType").LMT,
        order_type=_enum("OrderType").ROD,
        order_lot=(
            _enum("StockOrderLot").Common
            if order_lot == "Common"
            else _enum("StockOrderLot").IntradayOdd
        ),
        order_cond=_enum("StockOrderCond").Cash,
        account=account,
    )
    api.place_order.assert_called_once_with(contract, order)


def test_submit_stock_limit_order_falls_back_to_legacy_constants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for enum_name in (
        "Action",
        "StockPriceType",
        "OrderType",
        "StockOrderLot",
        "StockOrderCond",
    ):
        monkeypatch.delattr(sj, enum_name, raising=False)
        monkeypatch.delattr(sj_constant, enum_name, raising=False)

    account = SimpleNamespace(
        account_type=SimpleNamespace(name="Stock", value="S")
    )
    contract = object()
    order = object()
    api = SimpleNamespace(
        Contracts=SimpleNamespace(Stocks={"2330": contract}),
        Order=Mock(return_value=order),
        place_order=Mock(return_value="submitted"),
    )
    session = OrderSession(
        api_manager=Mock(),
        api=api,
        accounts=[account],
        simulation=True,
    )
    recommendation = OrderRecommendation("2330", "TSMC", "BUY", 100.5, 2)

    result = submit_stock_limit_order(
        session,
        account,
        recommendation,
        quantity=1,
        order_lot="Common",
    )

    assert result == "submitted"
    api.Order.assert_called_once_with(
        action="Buy",
        price=100.5,
        quantity=1,
        price_type="LMT",
        order_type="ROD",
        order_lot="Common",
        order_cond="Cash",
        account=account,
    )
    api.place_order.assert_called_once_with(contract, order)


def test_submit_intraday_odd_order_supports_alternate_legacy_constant_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(sj, "StockOrderLot", raising=False)
    monkeypatch.delattr(sj_constant, "StockOrderLot", raising=False)
    monkeypatch.delattr(sj_constant, "STOCK_ORDER_LOT_INTRADAYODD", raising=False)
    monkeypatch.setattr(
        sj_constant,
        "STOCK_ORDER_LOT_INTRADAY_ODD",
        "IntradayOdd",
        raising=False,
    )
    account = SimpleNamespace(
        account_type=SimpleNamespace(name="Stock", value="S")
    )
    contract = object()
    order = object()
    api = SimpleNamespace(
        Contracts=SimpleNamespace(Stocks={"2330": contract}),
        Order=Mock(return_value=order),
        place_order=Mock(return_value="submitted"),
    )
    session = OrderSession(
        api_manager=Mock(),
        api=api,
        accounts=[account],
        simulation=True,
    )
    recommendation = OrderRecommendation("2330", "TSMC", "BUY", 100.5, 2)

    result = submit_stock_limit_order(
        session,
        account,
        recommendation,
        quantity=1,
        order_lot="IntradayOdd",
    )

    assert result == "submitted"
    api.Order.assert_called_once_with(
        action=_enum("Action").Buy,
        price=100.5,
        quantity=1,
        price_type=_enum("StockPriceType").LMT,
        order_type=_enum("OrderType").ROD,
        order_lot="IntradayOdd",
        order_cond=_enum("StockOrderCond").Cash,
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
        Contracts=SimpleNamespace(Stocks={"2330": contract}),
        Order=Mock(return_value="order"),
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
