"""Lossless public-data contract. Prices are payout fractions, never percentages."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal

from . import COLLECTION_VERSION, SCHEMA_VERSION

Platform = Literal['polymarket', 'kalshi']


def timestamp(value, *, unit='iso') -> str | None:
    """Normalize an explicit source instant to UTC; preserve absence as None."""
    if value is None or value == '':
        return None
    if unit == 'iso':
        instant = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if instant.tzinfo is None:
            raise ValueError('source timestamp has no timezone')
    else:
        instant = datetime.fromtimestamp(float(Decimal(str(value)) / (1000 if unit == 'ms' else 1)), timezone.utc)
    return instant.astimezone(timezone.utc).isoformat()


@dataclass(frozen=True, kw_only=True)
class Source:
    platform: Platform
    endpoint: str
    raw_sha256: str
    received_at: str
    platform_at: str | None = None
    event_at: str | None = None
    collection_version: str = COLLECTION_VERSION
    schema_version: str = SCHEMA_VERSION


@dataclass(frozen=True, kw_only=True)
class Record:
    source: Source

    def to_dict(self):
        return {'kind': type(self).__name__, **asdict(self)}


@dataclass(frozen=True, kw_only=True)
class Event(Record):
    event_id: str
    title: str
    series_id: str | None
    categories: tuple[str, ...]
    status: str | None
    created_at: str | None
    closes_at: str | None


@dataclass(frozen=True, kw_only=True)
class Outcome:
    label: str
    token_id: str | None
    side: Literal['YES', 'NO'] | None


@dataclass(frozen=True, kw_only=True)
class Contract(Record):
    contract_id: str
    event_id: str | None
    condition_id: str | None
    question: str
    outcomes: tuple[Outcome, ...]
    status: str
    created_at: str | None
    closes_at: str | None
    currency: str
    native_price_unit: str
    tick_size: Decimal | None
    quantity_step: Decimal | None
    categories: tuple[str, ...] = ()
    price_ranges: tuple[dict, ...] = ()
    minimum_order_size: Decimal | None = None
    resolution_metadata: dict | None = None


@dataclass(frozen=True, kw_only=True)
class ResolutionRule(Record):
    contract_id: str
    version: str
    text: str
    secondary_text: str | None
    resolution_source: str | None


@dataclass(frozen=True, kw_only=True)
class Level:
    outcome: str
    token_id: str | None
    side: Literal['bid', 'ask']
    price: Decimal
    quantity: Decimal
    derived: bool = False


@dataclass(frozen=True, kw_only=True)
class OrderBookSnapshot(Record):
    contract_id: str
    token_id: str | None
    currency: str
    native_price_unit: str
    levels: tuple[Level, ...]
    sequence: int | None
    observation: Literal['rest', 'websocket']


@dataclass(frozen=True, kw_only=True)
class OrderBookDelta(Record):
    contract_id: str
    token_id: str | None
    outcome: str
    side: Literal['bid', 'ask']
    price: Decimal
    quantity: Decimal
    operation: Literal['set', 'add']
    sequence: int | None
    currency: str


@dataclass(frozen=True, kw_only=True)
class Trade(Record):
    trade_id: str
    contract_id: str
    token_id: str | None
    outcome: str | None
    price: Decimal
    quantity: Decimal
    aggressor_side: str | None
    currency: str


@dataclass(frozen=True, kw_only=True)
class PriceObservation(Record):
    contract_id: str
    token_id: str | None
    price: Decimal
    price_type: str
    currency: str


@dataclass(frozen=True, kw_only=True)
class FeeSchedule(Record):
    contract_id: str
    parameters: dict
    formula: str | None
    effective_at: str | None


@dataclass(frozen=True, kw_only=True)
class Settlement(Record):
    contract_id: str
    result: str | None
    status: str
    settled_at: str | None
    payout: Decimal | None


class Book:
    """Apply a synchronized stream; callers must reset after a transport gap."""

    def __init__(self, snapshot: OrderBookSnapshot):
        self.contract_id = snapshot.contract_id
        self.sequence = snapshot.sequence
        self.levels = {(v.outcome, v.side, v.price): v.quantity for v in snapshot.levels if not v.derived}

    def apply(self, delta: OrderBookDelta):
        if delta.contract_id != self.contract_id:
            raise ValueError('delta belongs to another contract')
        if self.sequence is not None and delta.sequence != self.sequence + 1:
            raise ValueError('sequence gap: obtain a new snapshot')
        key = delta.outcome, delta.side, delta.price
        quantity = delta.quantity if delta.operation == 'set' else self.levels.get(key, Decimal(0)) + delta.quantity
        if quantity < 0:
            raise ValueError('negative book quantity')
        if quantity == 0:
            self.levels.pop(key, None)
        else:
            self.levels[key] = quantity
        self.sequence = delta.sequence
