"""Bounded, non-executable conditional marks for independent research accounts."""
from dataclasses import dataclass, asdict
import hashlib
import json
import math

import pandas as pd

from factorlab.errors import SchemaError
from .session import ExecutionSession, _day

LABELS = ('SCENARIO_ONLY', 'NOT_HISTORICAL_VALUATION_CERTIFIED', 'NOT_EXECUTION_PRICE',
          'RIGHTS_UNSETTLED', 'NO_LIVE_MONEY')


@dataclass(frozen=True)
class ScenarioValuation:
    research_id: str
    symbol: str
    start: str
    end_exclusive: str
    mark: float
    source: str
    hindsight: bool = False
    public_after: str | None = None
    before_public_mark: float | None = None
    version: str = 'v1'
    source_document_sha256: str | None = None

    def __post_init__(self):
        if _day(self.start) >= _day(self.end_exclusive):
            raise SchemaError('SCENARIO_EMPTY_WINDOW')
        for price in (self.mark, self.before_public_mark):
            if price is not None and (not math.isfinite(price) or price < 0):
                raise SchemaError('SCENARIO_INVALID_MARK')
        if self.public_after is not None:
            _day(self.public_after)
            if self.before_public_mark is None:
                raise SchemaError('SCENARIO_PUBLICATION_REQUIRES_PRIOR_ASSUMPTION')

    @property
    def identity(self):
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()

    def active(self, day):
        return _day(self.start) <= day < _day(self.end_exclusive)

    def close_mark(self, day, symbol, row):
        if symbol != self.symbol or not self.active(day):
            return None
        if row is None or row.suspended != 1 or pd.notna(row.raw_close):
            raise SchemaError(f'SCENARIO_REASSESS_SOURCE_STATE: {day.date()}/{symbol}')
        if self.public_after is not None and day <= _day(self.public_after):
            return self.before_public_mark
        return self.mark


class ScenarioExecutionSession(ExecutionSession):
    """Explicit research account; no change to ordinary session or Sidecar contracts."""

    def __init__(self, engine, bars, benchmark, *, signal_date, valuation):
        self.scenario_valuation = valuation
        super().__init__(engine, bars, benchmark, signal_date=signal_date)

    def advance(self):
        if self.next_execution_date >= _day(self.scenario_valuation.end_exclusive):
            raise SchemaError('SCENARIO_EVENT_REASSESSMENT_REQUIRED: ' + self.scenario_valuation.end_exclusive)
        return super().advance()


def qualify_session_prices(snapshot, bars, marks):
    """Check observed marks and fills only for securities consumed this session."""
    import numpy as np
    PRICES = ['raw_open', 'raw_high', 'raw_low', 'raw_close']
    symbols = set(marks.loc[~marks.valuation_assumption_used.astype(bool), 'symbol'])
    symbols.update(fill['symbol'] for fill in snapshot.last_fills)
    source = bars.set_index('symbol').reindex(sorted(symbols))
    prices = source[PRICES + ['volume']].to_numpy(dtype=float)
    observed = (np.isfinite(prices).all(axis=1) & (prices > 0).all(axis=1)
                & source.raw_low.le(source[['raw_open', 'raw_close']].min(axis=1))
                & source.raw_high.ge(source[['raw_open', 'raw_close']].max(axis=1))
                & source.suspended.eq(0))
    day = snapshot.as_of.date()
    if not observed.all():
        raise SchemaError(f'UNQUALIFIED_OBSERVED_BAR: {day}/{observed.index[~observed][0]}')
    for fill in snapshot.last_fills:
        bar = source.loc[fill['symbol']]
        if bar.raw_open != fill['execution_price'] or bar.trade_status != 1 or pd.isna(bar.is_st):
            raise SchemaError(f'UNQUALIFIED_EXECUTION_OPEN: {day}/{fill["symbol"]}')


def advance(session, targets):
    signal_day = session.snapshot.as_of.normalize()
    if signal_day in targets:
        session.submit_targets(targets[signal_day])
    return session.advance()


def qualify_scenario(result, source, evidence, observations, valuation, day, *, expected_shares):
    """Ordinary evidence for all other holdings; separate identity for assumed marks."""
    from dataclasses import replace
    from factorlab.strategies.real_shared_portfolio import qualify_valuations
    mask = result.positions.symbol.eq(valuation.symbol) & result.positions.date.eq(day)
    ordinary = replace(result, positions=result.positions.loc[~mask])
    marks = qualify_valuations(ordinary, source, evidence, None,
                              observations=observations, session_date=day)
    held = result.positions.loc[mask]
    if len(held) != 1 or held.shares.iloc[0] != expected_shares:
        raise SchemaError('SCENARIO_RIGHTS_REASSESSMENT_REQUIRED')
    row = source.set_index('symbol').loc[valuation.symbol]
    price = valuation.close_mark(day, valuation.symbol, row)
    if price is None or held.mark_price.iloc[0] != price:
        raise SchemaError('SCENARIO_MARK_MISMATCH')
    fills = result.trades
    if (fills.symbol.eq(valuation.symbol) & fills.execution_date.eq(day)).any():
        raise SchemaError('SCENARIO_MARK_CANNOT_EXECUTE')
    nav = result.nav.portfolio_value.iloc[-1]
    assumed = dict(date=day, symbol=valuation.symbol, shares=expected_shares,
        observed_raw_close=None, valuation_price=price, valuation_source_date=valuation.start,
        valuation_policy=valuation.research_id, valuation_status='SCENARIO_CONDITIONAL_NOT_CERTIFIED',
        evidence_identity=valuation.identity, affected_portfolio_weight=expected_shares * price / nav,
        valuation_assumption_used=True, confirmed_suspended=True)
    return pd.DataFrame([*marks.to_dict('records'), assumed], columns=marks.columns)


def consume_scenario(state, valuation, *, expected_shares):
    session, accepted = state['session'], state['prior']
    marks, blocker = [state['prior_marks']], None
    for day in state['dates'][state['dates'] > state['baseline_day']]:
        try:
            snapshot = advance(session, state['plan'])
            candidate = session.result
            source = state['bars'].loc[state['bars'].date.eq(day)]
            qualified = qualify_scenario(candidate, source, state['evidence'],
                                         state['observations'], valuation, day, expected_shares=expected_shares)
            qualify_session_prices(snapshot, source, qualified)
        except SchemaError as exc:
            source = state['bars'].loc[state['bars'].date.eq(day) & state['bars'].symbol.eq(valuation.symbol)]
            blocker = dict(date=str(day.date()), reason=str(exc),
                source_state=json.loads(source[['suspended', 'st_status', 'is_st', 'raw_close']].to_json(orient='records')),
                failed_day_not_accepted=True)
            break
        accepted = candidate
        marks.append(qualified)
    return accepted, pd.concat(marks, ignore_index=True), blocker


def continue_qualified_fold(session, dates, targets, bars, evidence, observations, accepted, *, tracked_symbol):
    """Retain detached ledger frames from the last session to pass qualification."""
    from factorlab.strategies.real_shared_portfolio import qualify_valuations
    qualified, blocker = [], None
    for day in dates:
        previous = session.snapshot
        try:
            snapshot = advance(session, targets)
            candidate = session.result
            source = bars.loc[bars.date.eq(day)]
            marks = qualify_valuations(candidate, source, evidence, None,
                                       observations=observations, session_date=day)
            qualify_session_prices(snapshot, source, marks)
        except SchemaError as error:
            blocker = dict(date=str(day.date()), reason=str(error), prior_tracked_shares=sum(
                holding.shares for holding in previous.holdings if holding.symbol == tracked_symbol))
            break
        accepted = candidate
        qualified.append(marks)
    return accepted, qualified, blocker

