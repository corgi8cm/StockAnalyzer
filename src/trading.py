"""Validated Shioaji order-session helpers."""

from __future__ import annotations

import datetime
import json
import logging
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import shioaji as sj
from shioaji import constant as sj_constant

from src.api import ApiManager
from src.models import TradeSignal

logger = logging.getLogger(__name__)

# Append-only JSON Lines record of every order attempt and its outcome.
ORDER_AUDIT_PATH = Path(__file__).resolve().parent.parent / "order_audit.jsonl"


def _is_stock_account(account: sj.Account) -> bool:
    account_type = account.account_type
    return (
        getattr(account_type, "name", None) == "Stock"
        or getattr(account_type, "value", None) == "S"
    )


def _order_enum_value(
    enum_name: str,
    member_name: str,
    legacy_constant_name: str | tuple[str, ...],
) -> object:
    # Newer Shioaji exposes the enums on the package; older releases (1.3.x)
    # keep them in shioaji.constant.
    enum_type = getattr(sj, enum_name, None) or getattr(sj_constant, enum_name, None)
    if enum_type is not None:
        return getattr(enum_type, member_name)
    constant_names = (
        (legacy_constant_name,)
        if isinstance(legacy_constant_name, str)
        else legacy_constant_name
    )
    for constant_name in constant_names:
        try:
            return getattr(sj_constant, constant_name)
        except AttributeError:
            continue
    raise AttributeError(
        f"Shioaji does not provide a legacy constant for "
        f"{enum_name}.{member_name}; tried: {', '.join(constant_names)}"
    )


@dataclass(frozen=True)
class OrderRecommendation:
    """A per-stock limit price derived from its latest signal run."""

    code: str
    name: str
    action: str
    price: float
    signal_count: int


@dataclass
class OrderSession:
    """An authenticated Shioaji session and its available stock accounts."""

    api_manager: ApiManager
    api: sj.Shioaji
    accounts: list[sj.Account]
    simulation: bool

    def logout(self) -> None:
        """Close the Shioaji session."""
        self.api_manager.logout()


@dataclass(frozen=True)
class OrderSetup:
    """Loaded signal recommendations and a connected brokerage session."""

    session: OrderSession
    recommendations: list[OrderRecommendation]


def build_order_recommendations(
    signals: list[TradeSignal],
) -> list[OrderRecommendation]:
    """Reduce each stock's latest same-direction signals to one limit price."""
    grouped: dict[str, list[TradeSignal]] = {}
    for signal in signals:
        if signal.signal not in {"BUY", "SELL"}:
            raise ValueError(f"未知的買賣訊號「{signal.signal}」。")
        grouped.setdefault(signal.code, []).append(signal)

    recommendations: list[OrderRecommendation] = []
    for code, stock_signals in grouped.items():
        actions = {signal.signal for signal in stock_signals}
        if len(actions) != 1:
            raise ValueError(f"股票 {code} 的最新訊號方向不一致。")
        action = stock_signals[0].signal
        prices = [signal.close_price for signal in stock_signals]
        if not all(math.isfinite(price) and price > 0 for price in prices):
            raise ValueError(f"股票 {code} 的訊號收盤價無效。")
        recommendation = min(prices) if action == "BUY" else max(prices)
        latest_signal = max(
            stock_signals, key=lambda signal: signal.signal_date
        )
        recommendations.append(
            OrderRecommendation(
                code=code,
                name=latest_signal.name,
                action=action,
                price=recommendation,
                signal_count=len(stock_signals),
            )
        )
    return recommendations


def connect_order_session(
    api_key_path: str | Path,
    api_key_name: str,
    simulation: bool,
    ca_path: str | Path | None = None,
    ca_password: str | None = None,
    person_id: str | None = None,
) -> OrderSession:
    """Log in and return stock accounts, activating CA for live orders."""
    if not simulation and not all((ca_path, ca_password, person_id)):
        raise ValueError("正式模式必須提供 CA 憑證檔、憑證密碼及身分證字號。")

    api_manager = ApiManager()
    api = api_manager.login(
        Path(api_key_path),
        api_key_name,
        simulation=simulation,
    )
    try:
        if not simulation:
            api.activate_ca(
                str(ca_path),
                ca_password,
                person_id=person_id,
            )
        accounts = [
            account
            for account in api.list_accounts()
            if _is_stock_account(account)
        ]
        if not accounts:
            raise RuntimeError("登入後找不到可用的證券帳戶。")
    except Exception:
        try:
            api_manager.logout()
        except Exception:
            logger.exception("Failed to log out after order-session setup failed.")
        raise

    return OrderSession(
        api_manager=api_manager,
        api=api,
        accounts=accounts,
        simulation=simulation,
    )


def _price_limits(contract: Any) -> tuple[float, float] | None:
    """Return today's ``(limit_down, limit_up)`` when the contract has them."""
    try:
        limit_down = float(contract.limit_down)
        limit_up = float(contract.limit_up)
    except (AttributeError, TypeError, ValueError):
        return None
    if not (
        math.isfinite(limit_down)
        and math.isfinite(limit_up)
        and 0 < limit_down <= limit_up
    ):
        return None
    return limit_down, limit_up


def _trade_status(trade: object) -> dict[str, object]:
    status = getattr(trade, "status", None)
    order_id = getattr(status, "id", None) or getattr(status, "order_id", None)
    state = getattr(status, "status", None)
    return {
        "order_id": None if order_id is None else str(order_id),
        "status": None if state is None else str(getattr(state, "value", state)),
    }


def _write_order_audit(path: Path, record: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


def submit_stock_limit_order(
    session: OrderSession,
    account: sj.Account,
    recommendation: OrderRecommendation,
    quantity: int,
    order_lot: str,
    audit_path: Path | None = None,
) -> sj.Trade:
    """Submit one explicitly reviewed cash limit ROD order.

    The price must lie within the contract's daily limit-down/limit-up range.
    Every attempt is appended to ``audit_path`` (default ``ORDER_AUDIT_PATH``)
    before it is sent, then its outcome: ``rejected`` (failed validation),
    ``failed`` (the broker call raised) or ``submitted``. An order is never
    sent if its ``requested`` record cannot be written.
    """
    audit_path = audit_path or ORDER_AUDIT_PATH
    base_record: dict[str, object] = {
        **asdict(recommendation),
        "quantity": quantity,
        "order_lot": order_lot,
        "simulation": session.simulation,
        "broker_id": getattr(account, "broker_id", None),
        "account_id": getattr(account, "account_id", None),
    }

    def audit(event: str, **details: object) -> None:
        _write_order_audit(
            audit_path,
            {
                "time": datetime.datetime.now().isoformat(timespec="seconds"),
                "event": event,
                **base_record,
                **details,
            },
        )

    try:
        contract, order = _build_validated_order(
            session, account, recommendation, quantity, order_lot
        )
    except ValueError as error:
        audit("rejected", error=str(error))
        raise

    audit("requested")
    try:
        trade = session.api.place_order(contract, order)
    except Exception as error:
        try:
            audit("failed", error=str(error))
        except OSError:
            logger.exception("Failed to record order failure in %s", audit_path)
        raise
    try:
        audit("submitted", **_trade_status(trade))
    except OSError:
        logger.exception("Order was sent but could not be recorded in %s", audit_path)
    return trade


def _build_validated_order(
    session: OrderSession,
    account: sj.Account,
    recommendation: OrderRecommendation,
    quantity: int,
    order_lot: str,
) -> tuple[object, object]:
    if account not in session.accounts:
        raise ValueError("所選帳戶不屬於目前登入的證券帳戶。")
    if not _is_stock_account(account):
        raise ValueError("僅允許使用證券帳戶下單。")
    if quantity <= 0:
        raise ValueError("委託數量必須大於 0。")
    if not math.isfinite(recommendation.price) or recommendation.price <= 0:
        raise ValueError("建議委託價格無效。")
    if order_lot not in {"Common", "IntradayOdd"}:
        raise ValueError(f"不支援的委託單位「{order_lot}」。")
    if recommendation.action not in {"BUY", "SELL"}:
        raise ValueError(f"不支援的買賣方向「{recommendation.action}」。")

    try:
        contract = session.api.Contracts.Stocks[recommendation.code]
    except (KeyError, IndexError):
        contract = None
    if contract is None:
        raise ValueError(f"找不到股票 {recommendation.code} 的商品合約。")
    limits = _price_limits(contract)
    if limits is not None and not limits[0] <= recommendation.price <= limits[1]:
        raise ValueError(
            f"委託價 {recommendation.price:g} 超出 {recommendation.code} "
            f"今日漲跌停範圍 {limits[0]:g}～{limits[1]:g}。"
        )

    order = session.api.Order(
        action=_order_enum_value(
            "Action",
            "Buy" if recommendation.action == "BUY" else "Sell",
            "ACTION_BUY" if recommendation.action == "BUY" else "ACTION_SELL",
        ),
        price=recommendation.price,
        quantity=quantity,
        price_type=_order_enum_value(
            "StockPriceType",
            "LMT",
            "STOCK_PRICE_TYPE_LIMITPRICE",
        ),
        order_type=_order_enum_value("OrderType", "ROD", "ORDER_TYPE_ROD"),
        order_lot=_order_enum_value(
            "StockOrderLot",
            order_lot,
            "STOCK_ORDER_LOT_COMMON"
            if order_lot == "Common"
            else (
                "STOCK_ORDER_LOT_INTRADAYODD",
                "STOCK_ORDER_LOT_INTRADAY_ODD",
            ),
        ),
        order_cond=_order_enum_value(
            "StockOrderCond",
            "Cash",
            "STOCK_ORDER_COND_CASH",
        ),
        account=account,
    )
    return contract, order
