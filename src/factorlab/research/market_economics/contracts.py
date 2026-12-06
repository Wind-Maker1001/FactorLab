"""Versioned research terms; identity belongs to exchange_history.Contract."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from factorlab.data.exchange_history import Contract


class QuantityUnit(StrEnum):
    CONTRACTS = "contracts"
    BASE = "base"
    QUOTE = "quote"


def decimal(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError("a finite Decimal is required")
    return value


def instant(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("timezone-aware instant required")
    return value


@dataclass(frozen=True)
class TermsEvidence:
    source: str
    source_version: str
    observed_at: datetime
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    historical_verified: bool = False

    def __post_init__(self):
        if not self.source or not self.source_version:
            raise ValueError("source and source version required")
        instant(self.observed_at)
        if self.valid_from is not None:
            instant(self.valid_from)
        if self.valid_to is not None:
            instant(self.valid_to)
        if self.valid_to is not None and (self.valid_from is None or self.valid_to <= self.valid_from):
            raise ValueError("validity must be a nonempty half-open interval")
        if self.historical_verified and self.valid_from is None:
            raise ValueError("historical verification requires an effective start")

    def qualifies(self, at: datetime, *, known_at: datetime | None = None) -> bool:
        instant(at)
        if known_at is not None:
            instant(known_at)
        return (self.historical_verified and self.valid_from <= at
                and (self.valid_to is None or at < self.valid_to)
                and (known_at is None or self.observed_at <= known_at))


@dataclass(frozen=True)
class EconomicTerms:
    contract: Contract
    version: str
    evidence: TermsEvidence
    underlying: str
    margin_asset: str
    settlement_rule: str
    quantity_unit: QuantityUnit
    status: str
    listing_at: datetime | None
    expiry_at: datetime | None
    tick_size: Decimal | None
    lot_size: Decimal | None
    min_notional: Decimal | None

    def __post_init__(self):
        if not isinstance(self.contract, Contract) or not self.version or not self.underlying:
            raise ValueError("contract, terms version and underlying required")
        if not self.margin_asset or not self.settlement_rule or not self.status:
            raise ValueError("explicit margin, settlement rule and status required")
        if not isinstance(self.quantity_unit, QuantityUnit):
            raise ValueError("explicit quantity unit required")
        for value in (self.tick_size, self.lot_size, self.min_notional):
            if value is not None and decimal(value) <= 0:
                raise ValueError("increments and minimum notional must be positive")
        for value in (self.listing_at, self.expiry_at):
            if value is not None:
                instant(value)
        if self.listing_at is not None and self.expiry_at is not None and self.expiry_at <= self.listing_at:
            raise ValueError("expiry must follow listing")

    def qualifies(self, at: datetime, *, known_at: datetime | None = None) -> bool:
        return (self.evidence.qualifies(at, known_at=known_at)
                and self.listing_at is not None and self.listing_at <= at
                and (self.expiry_at is None or at < self.expiry_at))
