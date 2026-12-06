"""Research attribution of supplied amounts, not an account or execution engine."""
from dataclasses import dataclass
from decimal import Decimal
from datetime import datetime
from typing import Mapping

from .contracts import decimal, instant


@dataclass(frozen=True)
class Amount:
    value: Decimal | None
    currency: str
    reason: str | None = None

    def __post_init__(self):
        if not self.currency:
            raise ValueError("currency required")
        if self.value is not None:
            decimal(self.value)
        elif not self.reason:
            raise ValueError("unknown amount requires a reason")


@dataclass(frozen=True)
class FundingObservation:
    rate: Decimal
    currency: str
    source: str

    def __post_init__(self):
        decimal(self.rate)
        if not self.currency or not self.source:
            raise ValueError("funding rate currency and evidence required")


def funding_cashflow(observation: FundingObservation | None, *, confirmed: Amount | None = None) -> Amount:
    """An observed rate alone never proves a position-specific funding payment."""
    if confirmed is not None:
        if observation is not None and confirmed.currency != observation.currency:
            raise ValueError("funding currency mismatch")
        return confirmed
    if observation is None:
        raise ValueError("funding observation or confirmed cashflow required")
    return Amount(None, observation.currency, "observed rate is not a confirmed cashflow")


def holding_cost(currency: str, *, confirmed: Decimal | None = None) -> Amount:
    """Signed cost contribution: debits negative, rebates positive; unknown is not zero."""
    return Amount(confirmed, currency, "holding cost not established" if confirmed is None else None)


def value_in_currency(amount: Amount, target: str, *, fx: Decimal | None = None) -> Amount:
    """FX is target units per source unit; stablecoin parity is never inferred."""
    if not target:
        raise ValueError("target currency required")
    if amount.value is None:
        return Amount(None, target, amount.reason)
    if amount.currency == target:
        return Amount(amount.value, target)
    if fx is None:
        return Amount(None, target, "missing explicit FX rate")
    if decimal(fx) <= 0:
        raise ValueError("positive FX rate required")
    return Amount(amount.value * fx, target)


@dataclass(frozen=True)
class FXObservation:
    source_currency: str
    target_currency: str
    rate: Decimal
    effective_at: datetime
    available_at: datetime
    source: str
    source_version: str

    def __post_init__(self):
        if not all((self.source_currency, self.target_currency, self.source, self.source_version)):
            raise ValueError('explicit FX currencies and source identity required')
        if decimal(self.rate) <= 0:
            raise ValueError('positive FX rate required')
        instant(self.effective_at)
        instant(self.available_at)


def observed_value(amount: Amount, target: str, *, at: datetime,
                   observation: FXObservation | None, known_at: datetime | None = None) -> Amount:
    """Exact-time FX valuation; stale quotes require a separate explicit policy."""
    instant(at)
    if amount.currency == target:
        return value_in_currency(amount, target)
    if observation is None:
        return Amount(None, target, 'missing reliable FX observation')
    if (observation.source_currency, observation.target_currency) != (amount.currency, target):
        raise ValueError('FX pair differs from valuation currencies')
    if observation.effective_at != at:
        return Amount(None, target, 'FX observation does not cover valuation instant')
    if known_at is not None:
        instant(known_at)
        if observation.available_at > known_at:
            return Amount(None, target, 'FX observation unavailable at knowledge cutoff')
    return value_in_currency(amount, target, fx=observation.rate)


@dataclass(frozen=True)
class FXDecomposition:
    local: Decimal
    fx: Decimal
    cross: Decimal

    @property
    def total(self) -> Decimal:
        return self.local + self.fx + self.cross


def decompose_fx(start_value: Decimal, end_value: Decimal,
                 start_fx: Decimal, end_fx: Decimal) -> FXDecomposition:
    """Δ(VX) = ΔV·X0 + V0·ΔX + ΔV·ΔX; the interaction is a separate child."""
    for value in (start_value, end_value, start_fx, end_fx):
        decimal(value)
    if start_fx <= 0 or end_fx <= 0:
        raise ValueError("positive FX rates required")
    dv, dx = end_value - start_value, end_fx - start_fx
    return FXDecomposition(dv * start_fx, start_value * dx, dv * dx)


@dataclass(frozen=True)
class PriceDecomposition:
    price: Decimal
    reference: Decimal
    basis: Decimal


def decompose_price(price_component: Decimal, reference_component: Decimal) -> PriceDecomposition:
    """Reference and basis are children of price, not additional NAV components."""
    decimal(price_component)
    decimal(reference_component)
    return PriceDecomposition(price_component, reference_component, price_component - reference_component)


@dataclass(frozen=True)
class NAVReconciliation:
    nav_change: Decimal
    external_flow: Decimal
    economic_change: Decimal
    attributed: Decimal | None
    residual: Decimal | None
    unknown_components: tuple[str, ...]


def reconcile_nav(start_nav: Decimal, end_nav: Decimal, *, external_flow: Decimal,
                  components: Mapping[str, Decimal | None]) -> NAVReconciliation:
    """Reconcile existing, mutually exclusive top-level components in one currency.

    Fees and other costs are signed contributions. Price children (reference,
    basis) and FX children (local, fx, cross) must not accompany their parent.
    External deposits/withdrawals are removed, never counted as economic PnL.
    """
    for value in (start_nav, end_nav, external_flow):
        decimal(value)
    names = set(components)
    if "external_flow" in names:
        raise ValueError("external flow is not an economic component")
    if "price" in names and names.intersection({"reference", "basis"}):
        raise ValueError("price and its children cannot both be attributed")
    if "fx_total" in names and names.intersection({"local", "fx", "cross"}):
        raise ValueError("FX parent and children cannot both be attributed")
    unknown = tuple(name for name, value in components.items() if value is None)
    for value in components.values():
        if value is not None:
            decimal(value)
    change = end_nav - start_nav
    economic = change - external_flow
    total = None if unknown else sum(components.values(), Decimal(0))
    return NAVReconciliation(change, external_flow, economic, total,
                             None if total is None else economic - total, unknown)
