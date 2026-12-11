"""Independent execution valuation and evidence-qualified market-state adapters."""
import numpy as np
import pandas as pd

from factorlab.backtest.accounting import audit_accounting
from factorlab.errors import SchemaError


def audit_ledger(result, bars, initial_cash, *, valuation_prices=None):
    """Reconcile accounting and observed or independently qualified valuation marks."""
    audit = audit_accounting(result, bars, initial_cash)
    marked = result.positions.merge(bars[['date', 'symbol', 'raw_close']], on=['date', 'symbol'], how='left', validate='one_to_one')
    price = marked.raw_close
    if valuation_prices is not None:
        marked = marked.merge(valuation_prices[['date', 'symbol', 'valuation_price']],
            on=['date', 'symbol'], how='left', validate='one_to_one')
        price = marked.valuation_price
    if not np.allclose(marked.mark_price, price, rtol=0, atol=0):
        raise SchemaError('position uses an unobserved close mark' if valuation_prices is None
            else 'position uses an unqualified close mark')
    if not np.allclose(marked.market_value, marked.shares * price, rtol=1e-12):
        raise SchemaError('position valuation does not reconcile')
    return dict(audit, raw_close_marks=valuation_prices is None,
        qualified_marks=valuation_prices is not None)


EVIDENCE_CARRY_POLICY = 'LAST_OBSERVED_RAW_CLOSE_CARRY_ON_CONFIRMED_SUSPENSION'


OBSERVED_ONLY = 'OBSERVED_ONLY'


VALUATION_KEYS = ['date', 'symbol']


VALUATION_COLUMNS = [*VALUATION_KEYS, 'shares', 'raw_close', 'valuation_price', 'book_value',
    'valuation_status', 'valuation_policy', 'valuation_policy_version',
    'valuation_source_date', 'valuation_source_price_sha256',
    'suspension_document_sha256', 'nontradable']


def value_positions(positions, bars, evidence, *, policy, previous_observations):
    """Return one valuation per existing holding, never patching a raw bar.

    ``previous_observations`` maps symbols to the verified observation capsules
    accepted by MarketEvidence.carry. Unsupported missing marks remain unvaluable;
    invalid or incomplete evidence for an in-scope carry fails at consumption.
    """
    if policy not in (OBSERVED_ONLY, EVIDENCE_CARRY_POLICY):
        raise ValueError('unknown valuation policy')
    from dataclasses import asdict
    held = positions.loc[positions.shares.gt(0), VALUATION_KEYS + ['shares']]
    marked = held.merge(bars[VALUATION_KEYS + ['raw_close']], on=VALUATION_KEYS, how='left', validate='one_to_one')
    scoped = {(f.security, f.day) for f in evidence.facts if f.field == 'valuation_mark'}
    rows = []
    for position in marked.itertuples(index=False):
        day = pd.Timestamp(position.date).strftime('%Y-%m-%d')
        raw = position.raw_close
        row = dict.fromkeys(VALUATION_COLUMNS)
        row.update(date=position.date, symbol=position.symbol, shares=position.shares,
                   raw_close=raw, valuation_policy=policy, nontradable=True,
                   valuation_status='UNVALUABLE_POSITION')
        if pd.notna(raw) and np.isfinite(float(raw)) and float(raw) > 0:
            row.update(valuation_price=raw, book_value=position.shares * raw,
                       valuation_status='OBSERVED_MARKET_PRICE', valuation_source_date=day,
                       nontradable=None)
        elif policy == EVIDENCE_CARRY_POLICY and pd.isna(raw) and (position.symbol, day) in scoped:
            if position.shares != int(position.shares):
                raise SchemaError('nonintegral existing holding quantity')
            carry = evidence.carry(position.symbol, day, shares=int(position.shares),
                raw_close=None, previous_observation=previous_observations.get(position.symbol))
            fields = asdict(carry)
            row.update({key: value for key, value in fields.items() if key in row and key != 'raw_close'})
            row['book_value'] = carry.book_value
        rows.append(row)
    return pd.DataFrame(rows, columns=VALUATION_COLUMNS)


def audit_valuation_ledger(result, bars, initial_cash, evidence, *, policy, previous_observations):
    """Reconcile receipts and positions against explicit policy-valued holdings.

    Accounting uses the shared receipt audit; valuation eligibility is checked
    separately without manufacturing raw closes. An unvaluable holding blocks
    equity reconciliation.
    """
    marks = value_positions(result.positions, bars, evidence, policy=policy,
                           previous_observations=previous_observations)
    if marks.valuation_status.eq('UNVALUABLE_POSITION').any():
        raise SchemaError('UNVALUABLE_POSITION')
    nav, trades, positions = result.nav, result.trades, result.positions

    def equal(left, right, message, *, atol=1e-7):
        if not np.allclose(np.asarray(left, dtype=float), np.asarray(right, dtype=float),
                           rtol=1e-12, atol=atol):
            raise SchemaError(message)

    audit_accounting(result, bars, initial_cash)
    reconciled = positions.merge(marks[VALUATION_KEYS + ['valuation_price', 'book_value']], on=VALUATION_KEYS,
                                 how='left', validate='one_to_one')
    equal(reconciled.mark_price, reconciled.valuation_price, 'position mark differs from valuation policy', atol=0)
    equal(reconciled.market_value, reconciled.book_value, 'position valuation does not reconcile')
    value = marks.assign(book_value=marks.book_value.astype(float)).groupby('date').book_value.sum().reindex(nav.date, fill_value=0).to_numpy()
    equal(nav.cash.to_numpy() + value, nav.portfolio_value, 'equity ledger does not reconcile')
    return dict(status='PASSED', cash=True, shares=True, equity=True, fees=True,
                valuation_policy=policy, policy_marks=True,
                observed_positions=int(marks.valuation_status.eq('OBSERVED_MARKET_PRICE').sum()),
                assumed_positions=int(marks.valuation_status.eq('MODEL_VALUATION_ASSUMPTION').sum()))


def apply_issuer_execution_st(bars, evidence):
    """Apply the execution-only issuer facts to otherwise unknown adapter states."""
    from factorlab.data.market_evidence_sidecar import ST_EXECUTION_KNOWN
    data = bars.copy()
    for fact in evidence.facts:
        if fact.known_at_status != ST_EXECUTION_KNOWN:
            continue
        grant = evidence.fact(fact.security, fact.day, 'is_st', purpose='EXECUTION_STATE',
                              cutoff=f'{fact.day}T09:30:00+08:00')
        target = data.symbol.eq(grant.security) & data.date.eq(grant.day)
        if (target.sum() != 1 or not data.loc[target, 'st_status'].eq(2).all()
                or not data.loc[target, 'is_st'].isna().all()):
            raise SchemaError(f'TARGETED_ST_SOURCE_DRIFT: {grant.day}/{grant.security}')
        if grant.suspension_document_sha256 is not None and (
                not data.loc[target, 'suspended'].eq(1).all()
                or not data.loc[target, 'trade_status'].eq(0).all()
                or not data.loc[target, 'raw_close'].isna().all()):
            raise SchemaError(f'BOUNDED_SUSPENSION_SOURCE_DRIFT: {grant.day}/{grant.security}')
        data.loc[target, 'is_st'] = int(grant.candidate_value)
    return data


def qualify_valuations(result, bars, evidence, observation, *, observations=None, session_date=None):
    """Check engine marks against observed closes or independently approved carry."""
    from factorlab.errors import DataQualityError
    positions = result.positions
    if session_date is not None:
        positions = positions.loc[positions.date.eq(session_date)]
    rows = positions.merge(bars[['date', 'symbol', 'raw_close', 'suspended']],
        on=['date', 'symbol'], how='left', validate='one_to_one')
    output = []
    nav = result.nav.set_index('date').portfolio_value
    for row in rows.itertuples(index=False):
        day = str(row.date.date())
        observed = row.raw_close
        assumed = not np.isfinite(observed) or observed <= 0
        if assumed:
            if not pd.isna(observed) or row.suspended != 1:
                raise SchemaError(f'UNQUALIFIED_HELD_CLOSE: {day}/{row.symbol}')
            try:
                value = evidence.carry(row.symbol, day, shares=int(row.shares),
                    raw_close=None, previous_observation=(observation if observations is None
                        else observations.get(row.symbol)))
            except DataQualityError as exc:
                raise SchemaError(f'UNQUALIFIED_HELD_CLOSE: {day}/{row.symbol}: {exc}') from exc
            price = float(value.valuation_price)
            source_date, policy, status = value.valuation_source_date, EVIDENCE_CARRY_POLICY, value.valuation_status
            identity = value.suspension_document_sha256 + ':' + value.valuation_source_price_sha256
            fills = result.trades.loc[result.trades.execution_date.eq(row.date) & result.trades.symbol.eq(row.symbol)]
            if len(fills):
                raise SchemaError(f'TRADE_ON_CARRY_SESSION: {day}/{row.symbol}')
            prior = result.positions.loc[result.positions.symbol.eq(row.symbol) & result.positions.date.lt(row.date)]
            if prior.empty or prior.iloc[-1].shares != row.shares:
                raise SchemaError(f'CARRY_REQUIRES_EXISTING_UNCHANGED_HOLDING: {day}/{row.symbol}')
        else:
            price, source_date = float(observed), day
            policy, status, identity = 'OBSERVED_RAW_CLOSE', 'OBSERVED_RAW_CLOSE', evidence.source_manifest_sha256
        if row.mark_price != price:
            raise SchemaError(f'ENGINE_MARK_DIFFERS_FROM_QUALIFIED_PRICE: {day}/{row.symbol}')
        output.append(dict(date=row.date, symbol=row.symbol, shares=int(row.shares),
            observed_raw_close=None if pd.isna(observed) else float(observed),
            valuation_price=price, valuation_source_date=source_date, valuation_policy=policy,
            valuation_status=status, evidence_identity=identity,
            affected_portfolio_weight=row.shares * price / nav.loc[row.date],
            valuation_assumption_used=assumed, confirmed_suspended=row.suspended == 1))
    return pd.DataFrame(output, columns=['date', 'symbol', 'shares', 'observed_raw_close',
        'valuation_price', 'valuation_source_date', 'valuation_policy', 'valuation_status',
        'evidence_identity', 'affected_portfolio_weight', 'valuation_assumption_used', 'confirmed_suspended'])


def execution_state_bars(bars):
    data = bars.copy()
    data['trade_status'] = data.suspended.map({0: 1, 1: 0})
    data['is_st'] = data.st_status.where(data.st_status.isin([0, 1]))
    return data


def apply_signal_st(bars, evidence, *, security, day, cutoff):
    data = execution_state_bars(bars)
    target = data.symbol.eq(security) & data.date.eq(pd.Timestamp(day))
    fact = evidence.fact(security, day, 'is_st', purpose='SIGNAL_STATE', cutoff=cutoff)
    if (target.sum() != 1 or not data.loc[target, 'st_status'].eq(2).all()
            or not data.loc[target, 'suspended'].eq(0).all()
            or fact.candidate_value is not True):
        raise SchemaError(f'TARGETED_ST_SOURCE_DRIFT: {day}/{security}')
    data.loc[target, 'is_st'] = int(fact.candidate_value)
    return data


def apply_signal_designation(bars, evidence, *, security, day, cutoff):
    data = execution_state_bars(bars)
    target = data.symbol.eq(security) & pd.to_datetime(data.date).eq(pd.Timestamp(day))
    if target.any():
        fact = evidence.fact(security, day, 'is_st', purpose='SIGNAL_STATE', cutoff=cutoff)
        data.loc[target, 'is_st'] = int(fact.candidate_value)
        data.loc[target, 'trade_status'] = np.nan
    return data
