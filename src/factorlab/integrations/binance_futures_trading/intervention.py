"""Exchange-reported intervention evidence, separate from fills and funding."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from .account import instant
from .recovery import validate_income_row
from factorlab.trading.realtime import identity


@dataclass(frozen=True)
class ExchangeInterventionFact:
    account_id: str
    event_id: str
    symbol: str
    exchange_order_id: str | None
    event_time: datetime
    kind: str
    source: str
    order_client_id: str | None
    income_tran_id: str | None
    income_type: str | None
    trade_id: str | None
    asset: str | None
    amount: Decimal | None
    evidence: tuple[tuple[str, str], ...]


def insurance_clear_fact(account_id, row):
    time_ms, kind, amount, asset, symbol, tran_id, trade_id, sanitized = validate_income_row(row)
    if kind != 'INSURANCE_CLEAR':
        raise ValueError('INSURANCE_CLEAR income required')
    return ExchangeInterventionFact(
        account_id=account_id,
        event_id='binance-income:' + identity((account_id, kind, tran_id)),
        symbol=symbol, exchange_order_id=None, event_time=instant(time_ms),
        kind=kind, source='/fapi/v1/income', order_client_id=None,
        income_tran_id=tran_id, income_type=kind, trade_id=trade_id,
        asset=asset, amount=amount,
        evidence=tuple(sorted((key, str(value)) for key, value in sanitized.items())))
