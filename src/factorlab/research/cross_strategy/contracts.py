"""Evidence-qualified actual-account inputs for cross-strategy research."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

import numpy as np
import pandas as pd

Status = Literal["QUALIFIED", "DATA_LIMITED", "UNAVAILABLE"]


def _series(value: pd.Series, name: str) -> None:
    if not isinstance(value, pd.Series) or not isinstance(value.index, pd.DatetimeIndex):
        raise ValueError(f"{name} requires a DatetimeIndex Series")
    if not value.index.is_unique or not value.index.is_monotonic_increasing or value.index.hasnans:
        raise ValueError(f"{name} timestamps must be unique and ordered")


@dataclass(frozen=True)
class StrategyIdentity:
    strategy_id: str
    version: str

    def __post_init__(self):
        if not self.strategy_id or not self.version:
            raise ValueError("strategy and version are required")

    @property
    def label(self) -> str:
        return f"{self.strategy_id}@{self.version}"


@dataclass(frozen=True)
class AccountEquity:
    """Closing equity; external flows occur at the closing valuation, after P&L.

    Returns are (closing equity - net external flow) / preceding equity - 1.
    Costs already belong to closing equity and must not be subtracted again.
    """
    account_id: str
    capital_pool_id: str
    currency: str
    equity: pd.Series
    external_flows: pd.Series
    available_at: pd.Series
    shared: bool = False
    costs: pd.Series | None = None

    def __post_init__(self):
        for name in ("equity", "external_flows", "available_at"):
            _series(getattr(self, name), name)
        if not self.account_id or not self.capital_pool_id or not self.currency:
            raise ValueError("account, capital pool and currency are required")
        if not self.equity.index.equals(self.external_flows.index) or not self.equity.index.equals(self.available_at.index):
            raise ValueError("equity, flows and availability must align exactly")
        if self.costs is not None and not self.costs.index.equals(self.equity.index):
            raise ValueError("costs must align with equity")

    def returns(self) -> pd.Series:
        return (self.equity - self.external_flows) / self.equity.shift(1) - 1


@dataclass(frozen=True)
class StrategyInput:
    identity: StrategyIdentity
    account_id: str
    currency: str
    calendar: str
    return_period: str
    returns: pd.Series
    available_at: pd.Series
    evidence_status: str = "QUALIFIED"
    missingness: pd.Series | None = None
    actual_positions: pd.DataFrame | None = None
    fills: pd.DataFrame | None = None
    target_weights: pd.DataFrame | None = None
    attributed_pnl: pd.Series | None = None
    capital_employed: pd.Series | None = None
    costs: pd.Series | None = None
    return_definition: str = "net_simple_return"

    def __post_init__(self):
        _series(self.returns, "returns")
        _series(self.available_at, "available_at")
        if not self.returns.index.equals(self.available_at.index):
            raise ValueError("return availability must align exactly")
        if not all((self.account_id, self.currency, self.calendar, self.return_period, self.return_definition)):
            raise ValueError("account and return economic definitions are required")
        if np.isinf(self.returns.to_numpy(dtype=float)).any():
            raise ValueError("infinite returns are invalid")
        if self.missingness is not None and not self.missingness.index.equals(self.returns.index):
            raise ValueError("missingness must align exactly")
        if self.actual_positions is not None:
            required = {"timestamp", "asset", "quantity", "price", "multiplier", "currency", "available_at"}
            if not required.issubset(self.actual_positions.columns):
                raise ValueError(f"actual positions require {sorted(required)}")
        if self.fills is not None:
            required = {"timestamp", "asset", "quantity", "price", "cost", "currency", "available_at"}
            if not required.issubset(self.fills.columns):
                raise ValueError(f"fills require {sorted(required)}")


@dataclass(frozen=True)
class AlignedReturns:
    returns: pd.DataFrame
    available_at: pd.DataFrame
    statuses: dict[str, str]
    status: Status
    currency: str | None
    calendar: str | None
    return_period: str | None
    evidence: dict[str, str] = field(default_factory=dict)


def align_returns(strategies: list[StrategyInput] | tuple[StrategyInput, ...], *, decision_at=None) -> AlignedReturns:
    """Outer alignment preserves every declared strategy and missing observation."""
    if not strategies:
        raise ValueError("at least one declared strategy is required")
    labels = [s.identity.label for s in strategies]
    if len(set(labels)) != len(labels):
        raise ValueError("duplicate strategy identity")
    frame = pd.concat([s.returns.rename(s.identity.label) for s in strategies], axis=1).sort_index()
    availability = pd.concat([s.available_at.rename(s.identity.label) for s in strategies], axis=1).reindex(frame.index)
    definitions = {(s.currency, s.calendar, s.return_period, s.return_definition) for s in strategies}
    comparable = len(definitions) == 1
    statuses = {}
    for s in strategies:
        label = s.identity.label
        reasons = []
        if not comparable:
            reasons.append("INCOMPARABLE_ECONOMIC_DEFINITION")
        if s.evidence_status in {"UNAVAILABLE", "DATA_LIMITED", "FAILED"}:
            reasons.append(s.evidence_status)
        if frame[label].isna().any():
            reasons.append("MISSING_RETURNS")
        if availability[label].isna().any():
            reasons.append("MISSING_AVAILABILITY")
        known = availability[label].dropna().map(pd.Timestamp)
        if any(v < t for t, v in known.items()):
            reasons.append("AVAILABILITY_PRECEDES_OBSERVATION")
        if s.missingness is not None and s.missingness.fillna("").ne("").any():
            reasons.append("DECLARED_MISSINGNESS")
        statuses[label] = "|".join(reasons) if reasons else "QUALIFIED"
    status: Status = "QUALIFIED" if all(v == "QUALIFIED" for v in statuses.values()) else "DATA_LIMITED"
    if not comparable or any(s.evidence_status in {"FAILED", "UNAVAILABLE"} for s in strategies):
        status = "UNAVAILABLE"
    first = strategies[0]
    panel = AlignedReturns(frame, availability, statuses, status, first.currency if comparable else None,
                           first.calendar if comparable else None, first.return_period if comparable else None,
                           {s.identity.label: s.evidence_status for s in strategies})
    return strict_history(panel, decision_at) if decision_at is not None else panel


def strict_history(panel: AlignedReturns, decision_at, window: int | None = None) -> AlignedReturns:
    """Only observations and all their releases strictly before decision time."""
    cutoff = pd.Timestamp(decision_at)
    mask = panel.returns.index < cutoff
    for column in panel.available_at:
        mask &= panel.available_at[column].map(lambda x: pd.notna(x) and pd.Timestamp(x) < cutoff).to_numpy()
    values = panel.returns.loc[mask]
    if window is not None:
        if window < 1:
            raise ValueError("window must be positive")
        values = values.tail(window)
    availability = panel.available_at.loc[values.index]
    status = panel.status if len(values) >= 2 else "DATA_LIMITED"
    return AlignedReturns(values, availability, panel.statuses.copy(), status, panel.currency,
                          panel.calendar, panel.return_period, panel.evidence.copy())


def unique_account_equity(accounts: list[AccountEquity] | tuple[AccountEquity, ...]) -> pd.DataFrame:
    """One valuation per capital pool: overlapping account/pool declarations reject."""
    if len({a.account_id for a in accounts}) != len(accounts):
        raise ValueError("duplicate account equity")
    if len({a.capital_pool_id for a in accounts}) != len(accounts):
        raise ValueError("capital pool equity would be double counted")
    if len({a.currency for a in accounts}) > 1:
        raise ValueError("account currencies require explicit conversion before aggregation")
    return pd.concat([a.equity.rename(a.account_id) for a in accounts], axis=1)


def independent_account_returns(strategy: StrategyInput, account: AccountEquity) -> pd.Series:
    if strategy.account_id != account.account_id or strategy.currency != account.currency:
        raise ValueError("strategy/account identity mismatch")
    if account.shared:
        raise ValueError("shared equity cannot manufacture a strategy NAV; use attributed P&L and capital")
    return account.returns()


def attributed_capital_returns(strategy: StrategyInput, account: AccountEquity) -> pd.Series:
    """Attributed net P&L / actual beginning-period employed capital, not account NAV.

    Capital employed is indexed by the P&L interval it finances; costs must already
    be included in attributed_pnl, exactly as they are in independent net equity.
    """
    if strategy.account_id != account.account_id or strategy.currency != account.currency:
        raise ValueError("strategy/account identity mismatch")
    if strategy.attributed_pnl is None or strategy.capital_employed is None:
        raise ValueError("shared strategy returns require attributed net P&L and actual employed capital")
    pnl, capital = strategy.attributed_pnl, strategy.capital_employed
    _series(pnl, "attributed P&L")
    _series(capital, "capital employed")
    if not pnl.index.equals(capital.index):
        raise ValueError("attributed P&L and actual capital must align exactly")
    if (capital.dropna() <= 0).any():
        raise ValueError("attributed returns require positive actual capital")
    return pnl / capital


def reconcile_shared_account(account: AccountEquity, strategies: tuple[StrategyInput, ...],
                             *, unallocated_net_pnl: pd.Series, tolerance: float = 1e-8) -> dict:
    """Reconcile attributed economics against one actual account, not sleeve NAVs.

    Unallocated P&L includes cash interest and account-level costs not attributed
    to a strategy. It is explicit even when economically zero.
    """
    if not account.shared or not strategies:
        raise ValueError('a shared account and declared strategies are required')
    if len({s.identity.label for s in strategies}) != len(strategies):
        raise ValueError('duplicate shared strategy identity')
    index = account.equity.index
    if not unallocated_net_pnl.index.equals(index):
        raise ValueError('unallocated P&L must align with actual equity')
    pnl, capital = [], []
    for strategy in strategies:
        attributed_capital_returns(strategy, account)
        if not strategy.attributed_pnl.index.equals(index):
            raise ValueError('shared attribution must align with actual account')
        pnl.append(strategy.attributed_pnl)
        capital.append(strategy.capital_employed)
    values = pd.concat(pnl, axis=1)
    occupied = pd.concat(capital, axis=1)
    actual = account.equity.diff()-account.external_flows
    if (values.iloc[1:].isna().any().any() or occupied.iloc[1:].isna().any().any()
            or unallocated_net_pnl.iloc[1:].isna().any() or actual.iloc[1:].isna().any()):
        return {'status': 'DATA_LIMITED', 'reason': 'MISSING_SHARED_ATTRIBUTION'}
    residual = actual-values.sum(axis=1)-unallocated_net_pnl
    capital_excess = occupied.sum(axis=1)-account.equity.shift(1)
    reconciled = bool((residual.iloc[1:].abs() <= tolerance).all()
                      and (capital_excess.iloc[1:] <= tolerance).all())
    return {'status': 'QUALIFIED' if reconciled else 'DATA_LIMITED',
            'reason': None if reconciled else 'SHARED_ACCOUNT_RECONCILIATION_FAILED',
            'pnl_residual': residual, 'capital_excess': capital_excess}
