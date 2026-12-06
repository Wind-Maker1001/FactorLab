"""Alpaca account facts and cash-only order validation."""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import re

from factorlab.trading.contracts import Market

D = Decimal
ZERO = D("0")


def instant(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


@dataclass(frozen=True)
class AlpacaAccount:
    account_id: str
    equity: Decimal
    cash: Decimal
    buying_power: Decimal
    status: str
    trading_blocked: bool
    account_blocked: bool
    observed_at: datetime
    initial_margin: Decimal | None = None
    regt_buying_power: Decimal | None = None
    daytrading_buying_power: Decimal | None = None
    non_marginable_buying_power: Decimal | None = None
    maintenance_margin: Decimal | None = None
    last_equity: Decimal | None = None
    multiplier: Decimal | None = None
    shorting_enabled: bool = False
    pattern_day_trader: bool = False
    trade_suspended_by_user: bool = False
    transfers_blocked: bool = False
    long_market_value: Decimal | None = None
    short_market_value: Decimal | None = None
    sma: Decimal | None = None

    @classmethod
    def from_payload(cls, row):
        if row["currency"] != "USD":
            raise ValueError("Alpaca account must use USD")
        return cls(row["id"], D(row["equity"]), D(row["cash"]), D(row["buying_power"]),
                   row["status"], row["trading_blocked"], row["account_blocked"],
                   datetime.now(timezone.utc),
                   **{name: None if row.get(name) is None else D(row[name])
                      for name in ('initial_margin', 'regt_buying_power',
                                   'daytrading_buying_power', 'non_marginable_buying_power',
                                   'maintenance_margin', 'last_equity', 'multiplier',
                                   'long_market_value', 'short_market_value', 'sma')},
                   shorting_enabled=row.get('shorting_enabled', False),
                   pattern_day_trader=row.get('pattern_day_trader', False),
                   trade_suspended_by_user=row.get('trade_suspended_by_user', False),
                   transfers_blocked=row.get('transfers_blocked', False))


def maintenance_rate(price, *, short, asset_requirement):
    """Asset percentage with Alpaca long-price and short per-share maintenance floors."""
    requirement = asset_requirement / D(100)
    if short:
        floor = max(D(1), D('2.5') / price) if price < D(5) else max(D('.3'), D(5) / price)
        return max(requirement, floor)
    floor = D(1) if price < D('2.50') else (D('.5') if price <= D(6) else D('.3'))
    return max(requirement, floor)


def opening_maintenance_per_share(price, *, short, asset_requirement):
    """Reserve the greatest maintenance over prices executable within a limit."""
    amount = price * maintenance_rate(price, short=short, asset_requirement=asset_requirement)
    if short:
        return amount
    return max(amount, min(price, D('2.50')), min(price, D(6)) * D('.5'))


def order_parameters(intent, asset):
    if intent.market != Market.ALPACA_US_EQUITY:
        raise ValueError("Alpaca market identity required")
    if not re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,14}", intent.instrument_id):
        raise ValueError("invalid equity symbol")
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,48}", intent.client_order_id):
        raise ValueError("invalid Alpaca client_order_id")
    if asset["symbol"] != intent.instrument_id or asset["class"] != "us_equity":
        raise ValueError("asset identity mismatch")
    if asset["status"] != "active" or not asset["tradable"]:
        raise ValueError("asset is not tradable")
    if intent.reduce_only or intent.position_side is not None:
        raise ValueError("Alpaca spot orders do not accept derivatives flags")
    if intent.extended_hours and (intent.order_type.value != 'LIMIT' or intent.time_in_force != 'DAY'):
        raise ValueError('extended-hours equity orders require LIMIT DAY')
    fractional = intent.quantity != intent.quantity.to_integral_value()
    if intent.quantity.as_tuple().exponent < -9:
        raise ValueError("quantity supports at most nine decimal places")
    if fractional and (not asset["fractionable"] or intent.time_in_force != "DAY"):
        raise ValueError("fractional equity orders require a fractionable asset and DAY")
    if intent.limit_price is not None:
        tick = D("0.01") if intent.limit_price >= 1 else D("0.0001")
        if intent.limit_price % tick:
            raise ValueError("limit price violates Alpaca tick size")
    return {"symbol": intent.instrument_id, "qty": str(intent.quantity),
            "side": intent.side.value.lower(), "type": intent.order_type.value.lower(),
            "time_in_force": intent.time_in_force.lower(), "client_order_id": intent.client_order_id,
            **({"limit_price": str(intent.limit_price)} if intent.limit_price is not None else {}),
            **({'extended_hours': True} if intent.extended_hours else {})}
