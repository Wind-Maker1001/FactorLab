"""Strict observed-calendar adapter over the existing shared-account executor."""
from datetime import date

import numpy as np
import pandas as pd

from factorlab.backtest.execution import AShareExecutionBacktester, ExecutionBacktestConfig
from factorlab.backtest.fees import FeeRule, FeeSchedule
from factorlab.errors import SchemaError
from factorlab.evaluation.research import EvaluationContext, ResearchEvaluation


class InputBlocked(SchemaError):
    """The annual account cannot be valued without inventing observations."""


def validate_panel(bars, calendar, symbols):
    """Require observed positive OHLC for every security/session; never carry marks."""
    dates = pd.DatetimeIndex(calendar)
    expected = pd.MultiIndex.from_product([dates, sorted(symbols)], names=['date', 'symbol'])
    if bars.duplicated(['date', 'symbol']).any():
        raise InputBlocked('DUPLICATE_SECURITY_SESSION')
    index = pd.MultiIndex.from_frame(bars[['date', 'symbol']])
    if len(expected.difference(index)) or len(index.difference(expected)):
        raise InputBlocked('UNALIGNED_OBSERVED_CALENDAR')
    prices = bars[['raw_open', 'raw_high', 'raw_low', 'raw_close']].to_numpy(dtype=float)
    if not np.isfinite(prices).all() or (prices <= 0).any():
        raise InputBlocked('MISSING_OR_INVALID_OHLC_NO_STALE_VALUATION')
    if ((bars.raw_low > bars[['raw_open', 'raw_close']].min(axis=1)).any()
            or (bars.raw_high < bars[['raw_open', 'raw_close']].max(axis=1)).any()
            or not bars.trade_status.isin([0, 1]).all() or not bars.is_st.isin([0, 1]).all()):
        raise InputBlocked('INVALID_OHLC_OR_STATUS')


def monthly_targets(history, calendar, symbols, scheme, *, lookback=20, maximum=5, cap=.2):
    """Close-to-close t/t-20 momentum; lexical tie-break; no future observations."""
    dates = pd.DatetimeIndex(calendar)
    signal_days = dates.to_series().groupby(dates.to_period('M')).first()
    close = history.pivot(index='date', columns='symbol', values='raw_close').sort_index()
    rows, decisions = [], []
    for day in signal_days:
        if day == dates[-1]:
            decisions.append(dict(date=day, reason='NO_NEXT_OBSERVED_OPEN', eligible=0, selected=0))
            continue
        selected = list(sorted(symbols))
        reason = 'EQUAL_WEIGHT'
        eligible = len(selected)
        if scheme == 'momentum':
            observed = close.loc[:day, sorted(symbols)]
            if len(observed) <= lookback:
                selected, eligible, reason = [], 0, 'INSUFFICIENT_HISTORY_CASH'
            else:
                momentum = observed.iloc[-1] / observed.iloc[-1-lookback] - 1
                ranked = momentum[np.isfinite(momentum)].rename('momentum').reset_index()
                ranked = ranked.sort_values(['momentum', 'symbol'], ascending=[False, True])
                eligible = len(ranked)
                selected = ranked.symbol.head(maximum).tolist()
                reason = 'RANKED_RAW_CLOSE_MOMENTUM' if selected else 'NO_ELIGIBLE_SECURITY_CASH'
        elif scheme != 'equal_weight':
            raise ValueError('unknown portfolio scheme')
        weight = (min(1 / len(selected), cap) if scheme == 'momentum' else 1 / len(selected)) if selected else 0
        # Explicit zeros encode an empty complete snapshot without synthetic securities.
        rows.extend(dict(date=day, symbol=symbol, target_weight=weight if symbol in selected else 0.)
                    for symbol in sorted(symbols))
        decisions.append(dict(date=day, reason=reason, eligible=eligible, selected=len(selected)))
    return pd.DataFrame(rows, columns=['date', 'symbol', 'target_weight']), pd.DataFrame(decisions)


def audit_accounting(result, bars, initial_cash):
    """Reconcile shared-account receipts independently of valuation eligibility."""
    nav, trades, positions = result.nav, result.trades, result.positions
    flow = trades.assign(date=trades.execution_date,
        cash_flow=np.where(trades.side.eq('buy'), -trades.trade_notional, trades.trade_notional) - trades.transaction_cost)
    if not np.allclose(trades.cash_after, initial_cash + flow.cash_flow.cumsum(), rtol=1e-12, atol=1e-7):
        raise SchemaError('per-trade cash receipt does not reconcile')
    if not np.allclose(trades.trade_notional, trades.executed_shares * trades.execution_price, rtol=1e-12):
        raise SchemaError('executed notional does not reconcile')
    components = trades[['commission', 'stamp_duty', 'transfer_fee', 'side_fee', 'slippage']].sum(axis=1)
    if not np.allclose(components, trades.transaction_cost, rtol=1e-12, atol=1e-7):
        raise SchemaError('fee components do not reconcile')
    cash = initial_cash + flow.groupby('date').cash_flow.sum().reindex(nav.date, fill_value=0).cumsum().to_numpy()
    if not np.allclose(cash, nav.cash, rtol=1e-12, atol=1e-7):
        raise SchemaError('cash ledger does not reconcile to executed trades and fees')
    value = positions.groupby('date').market_value.sum().reindex(nav.date, fill_value=0).to_numpy()
    if not np.allclose(nav.cash + value, nav.portfolio_value, rtol=1e-12, atol=1e-7):
        raise SchemaError('equity ledger does not reconcile')
    if not np.allclose(nav.strategy_nav, nav.portfolio_value / initial_cash, rtol=1e-12):
        raise SchemaError('normalized equity does not reconcile')
    signed = trades.assign(date=trades.execution_date,
        shares=np.where(trades.side.eq('buy'), trades.executed_shares, -trades.executed_shares))
    symbols = sorted(set(bars.symbol))
    balances = signed.pivot_table(index='date', columns='symbol', values='shares', aggfunc='sum')
    balances = balances.reindex(index=pd.DatetimeIndex(nav.date), columns=symbols).fillna(0).cumsum()
    recorded = positions.pivot_table(index='date', columns='symbol', values='shares', aggfunc='sum')
    recorded = recorded.reindex(index=pd.DatetimeIndex(nav.date), columns=symbols).fillna(0)
    if not np.array_equal(balances.to_numpy(), recorded.to_numpy()):
        raise SchemaError('position ledger does not reconcile to executions')
    costs = trades.groupby('execution_date').transaction_cost.sum().reindex(nav.date, fill_value=0)
    if not np.allclose(costs, nav.transaction_cost, rtol=1e-12, atol=1e-7):
        raise SchemaError('daily costs do not reconcile')
    return dict(status='PASSED', cash=True, shares=True, equity=True, fees=True)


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


def execute(history, calendar, symbols, reference, scheme, config):
    dates = pd.DatetimeIndex(calendar)
    bars = history.loc[history.date.isin(dates)].copy()
    validate_panel(bars, dates, symbols)
    validate_panel(reference, dates, [config['execution_reference_symbol']])
    targets, decisions = monthly_targets(history, dates, symbols, scheme,
        lookback=config['momentum_lookback'], maximum=config['momentum_max_holdings'], cap=config['momentum_weight_cap'])
    if targets.empty:
        raise InputBlocked('NO_SIGNAL_WITH_NEXT_OBSERVED_OPEN')
    engine = AShareExecutionBacktester(ExecutionBacktestConfig(initial_cash=config['initial_cash'],
        benchmark_open_price_column='raw_open', benchmark_close_price_column='raw_close'),
        FeeSchedule([FeeRule(effective_from=date(1990, 1, 1), **config['fees'])]))
    result = engine.run_target_weights(targets, bars, reference)
    audit = audit_ledger(result, bars, config['initial_cash'])
    return result, targets, decisions, audit


def evaluate(result, calendar, config, scheme, *, source_kind='REAL_CANDIDATE'):
    """Use zero-interest cash as the evaluation comparator, not a market index."""
    dates = pd.DatetimeIndex(calendar)
    nav = result.nav.set_index('date').reindex(dates)
    # The first close signal precedes any order: the account is genuinely cash.
    leading = nav.strategy_nav.isna()
    if not dates[leading].equals(dates[:1]):
        raise SchemaError('executor omitted sessions other than the initial cash signal day')
    nav.loc[leading, ['strategy_nav', 'portfolio_value', 'cash', 'holdings', 'transaction_cost', 'turnover',
                      'buy_notional', 'sell_notional', 'executed_orders']] = [1., config['initial_cash'], config['initial_cash'], 0, 0., 0., 0., 0., 0]
    nav['strategy_return'] = nav.strategy_nav.pct_change(fill_method=None).fillna(0.)
    nav['execution_reference_nav'] = nav.benchmark_nav
    nav['benchmark_nav'], nav['benchmark_return'] = 1., 0.
    nav['excess_nav'] = nav.strategy_nav
    nav['exposure'] = 1 - nav.cash / nav.portfolio_value
    weights = result.positions.groupby('date').weight
    nav['concentration_hhi'] = weights.apply(lambda s: float(s.pow(2).sum())).reindex(dates, fill_value=0.)
    nav['maximum_security_weight'] = weights.max().reindex(dates, fill_value=0.)
    nav = nav.rename_axis('date').reset_index()
    context = EvaluationContext(dataset_id=config['bars_sha256'], universe_id='P6_R01_FROZEN_ANNUAL',
        label=config['return_basis'], label_id='RAW_PRICE', benchmark_id='MODEL_CASH_ZERO_RETURN_NOT_INDEX',
        calendar=tuple(dates.strftime('%Y-%m-%d')), holding_days=1, source_kind=source_kind)
    evaluation = ResearchEvaluation(context).portfolio(scheme, nav, trades=result.trades, positions=result.positions)
    metrics = {name: metric.value for name, metric in evaluation.metrics.items()}
    metrics.update(average_exposure=float(nav.exposure.mean()), average_concentration_hhi=float(nav.concentration_hhi.mean()),
        maximum_security_weight=float(nav.maximum_security_weight.max()), rejection_count=len(result.rejections),
        rejection_reasons=result.rejections.reason.value_counts().to_dict(),
        mean_absolute_target_deviation=float(result.target_comparison.weight_deviation.abs().mean()),
        maximum_absolute_target_deviation=float(result.target_comparison.weight_deviation.abs().max()),
        fees={name: float(result.trades[name].sum()) for name in ['commission', 'stamp_duty', 'transfer_fee', 'side_fee', 'slippage', 'transaction_cost']},
        market_index_status='UNAVAILABLE', total_return_status='TOTAL_RETURN_UNAVAILABLE', total_return=None)
    return nav, evaluation, metrics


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


def audit_frozen_fees(result, config):
    """Recalculate each receipt through the same frozen fee schedule."""
    from datetime import date
    from factorlab.backtest.fees import FeeRule, FeeSchedule
    schedule = FeeSchedule([FeeRule(effective_from=date(1990, 1, 1), **config['fees'])])
    for trade in result.trades.itertuples(index=False):
        expected = schedule.calculate(trade.execution_date, trade.side, trade.trade_notional)
        for field in ('commission', 'stamp_duty', 'transfer_fee', 'side_fee', 'slippage'):
            if not np.isclose(getattr(trade, field), getattr(expected, field), rtol=1e-12, atol=1e-7):
                raise SchemaError(f'FROZEN_FEE_RECEIPT_MISMATCH: {trade.execution_date}/{trade.symbol}/{field}')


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
