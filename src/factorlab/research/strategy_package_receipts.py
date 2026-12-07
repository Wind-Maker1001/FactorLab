"""Evidence-limited consumption of actual daily StrategyPackage replay artifacts."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.evaluation.overfitting import SearchEvidence, evaluate_overfitting
from factorlab.evaluation.research import EvaluationContext, MetricValue, ResearchEvaluation
from factorlab.metrics.robustness import bootstrap_uncertainty
from factorlab.research.parameter_surface import METRICS as SURFACE_METRICS, SurfaceRow, metric as surface_metric
from factorlab.research.cross_strategy.contracts import (
    AccountEquity, StrategyIdentity, StrategyInput, align_returns, independent_account_returns,
)
from factorlab.research.cross_strategy.diagnostics import aggregate_exposures, diagnose_returns
from factorlab.research.execution_tca.core import Benchmark, Context, Observation, analyze_order
from factorlab.trading.contracts import Market, OrderEvent, OrderIntent, OrderStatus, OrderType, Side


def _json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _frame(path):
    return pd.read_parquet(path) if Path(path).suffix == '.parquet' else pd.DataFrame(_json(path))


@dataclass(frozen=True)
class ReplayReceipts:
    strategy: StrategyInput
    account: AccountEquity
    tca: tuple[dict, ...]
    rejections: pd.DataFrame
    evidence: dict


def consume_replay(output_dir, inputs, *, run_id: str, strategy_id: str | None = None):
    """Bind replay economics to one explicitly independent, run-scoped capital pool.

    TCA orders are reconstructed single-fill analytical units, not original order
    lifecycles. Rejections remain separate because fills do not encode requested
    quantities, cancellations or rejected-order identity.
    """
    if not run_id or not run_id.strip():
        raise ValueError('explicit independent run_id required')
    out = Path(output_dir)
    study = _json(out / 'study.json')
    definition = study['definition']
    if definition['output_level'] not in {'standard', 'full'}:
        raise ValueError('standard/full replay artifacts required')
    for name, digest in study['input_hashes'].items():
        if sha256(Path(inputs[name]).read_bytes()).hexdigest() != digest:
            raise ValueError('immutable input identity mismatch: ' + name)
    nav, trades, sparse = (_frame(out / (name + '.parquet')) for name in ('nav', 'trades', 'positions'))
    nav['date'] = pd.to_datetime(nav.date, utc=True)
    index = pd.DatetimeIndex(nav.date)
    available = pd.Series(pd.to_datetime(nav.valuation_at, utc=True).array, index=index)
    currency = definition['account']['currency']
    initial = definition['account']['initial_cash']
    equity = pd.Series(nav.nav.to_numpy() * initial, index=index)
    costs = pd.Series(0., index=index)
    if not trades.empty:
        trades['date'] = pd.to_datetime(trades.date, utc=True)
        costs = trades.groupby('date').fee.sum().reindex(index, fill_value=0.)
    # The pre-window cash valuation makes the first net return nav[0]-1,
    # exactly as in ResearchEvaluation, without debiting fees a second time.
    origin = index[0] - pd.Timedelta(days=1)
    account_index = pd.DatetimeIndex([origin]).append(index)
    account = AccountEquity(run_id, 'replay-pool:' + run_id, currency,
        pd.concat([pd.Series([initial], index=[origin]), equity]),
        pd.Series(0., index=account_index),
        pd.concat([pd.Series([available.iloc[0]], index=[origin]), available]),
        costs=pd.concat([pd.Series([0.], index=[origin]), costs]))
    bars = _frame(inputs['bars'])
    bars['date'] = pd.to_datetime(bars.date, utc=True)
    calendar = pd.DataFrame(_json(inputs['calendar'])['sessions'])
    calendar['date'] = pd.to_datetime(calendar.date, utc=True)
    calendar['close'] = pd.to_datetime(calendar.close, utc=True)
    calendar['open'] = pd.to_datetime(calendar.open, utc=True)
    journal = out / 'decisions.json'
    receipts = (_json(journal) if journal.exists() else
                [json.loads(line) for line in (out / 'decision_receipts.jsonl').read_text().splitlines()])
    decisions = {pd.Timestamp(r['event_id'].removeprefix('close:')): r for r in receipts if not r['historical']}
    dense = pd.MultiIndex.from_product([index, definition['symbols']], names=['date', 'instrument_id']).to_frame(index=False)
    if sparse.empty:
        dense['quantity'] = 0.
    else:
        sparse['date'] = pd.to_datetime(sparse.date, utc=True)
        dense = dense.merge(sparse[['date', 'instrument_id', 'quantity']], how='left', validate='one_to_one')
        dense['quantity'] = dense.quantity.fillna(0.)
    dense = dense.merge(bars[['date', 'instrument_id', 'raw_close']], validate='one_to_one')
    positions = pd.DataFrame(dict(timestamp=dense.date, asset=dense.instrument_id,
        quantity=dense.quantity, price=dense.raw_close, multiplier=1., currency=currency,
        available_at=dense.date.map(available)))
    fills = pd.DataFrame(columns=['timestamp', 'asset', 'quantity', 'price', 'cost', 'currency', 'available_at'])
    if not trades.empty:
        fills = pd.DataFrame(dict(timestamp=trades.date, asset=trades.instrument_id,
            quantity=np.where(trades.side.str.lower().eq('buy'), trades.quantity, -trades.quantity),
            price=trades.price, cost=trades.fee, currency=currency,
            available_at=pd.to_datetime(trades.execution_at, utc=True)))
    identity = StrategyIdentity(strategy_id or run_id, definition['package_id'])
    strategy = StrategyInput(identity, run_id, currency, definition['market'], 'daily',
        equity / account.equity.shift().reindex(index) - 1, available,
        evidence_status='DATA_LIMITED', actual_positions=positions, fills=fills, costs=costs)
    net = independent_account_returns(strategy, account).reindex(index)
    strategy = StrategyInput(identity, run_id, currency, definition['market'], 'daily', net, available,
        evidence_status='DATA_LIMITED', actual_positions=positions, fills=fills, costs=costs)
    source_class = 'SYNTHETIC' if definition['data']['source_kind'] == 'SYNTHETIC' else 'HISTORICAL_REPLAY'
    analyses = []
    for number, trade in trades.iterrows():
        at = pd.Timestamp(trade.execution_at)
        prior = calendar.loc[calendar.close < at].iloc[-1]
        decision_at = prior.close
        receipt = decisions.get(decision_at)
        benchmark = None
        if receipt is not None:
            row = bars.loc[(bars.date == prior.date) & (bars.instrument_id == trade.instrument_id)].iloc[0]
            known = pd.Timestamp(row.get('available_at', decision_at))
            if known <= decision_at:
                benchmark = Benchmark(D(str(row.raw_close)), decision_at.to_pydatetime(),
                    'immutable-bars:' + study['input_hashes']['bars'] + ':receipt:' + receipt['digest'])
        order_id = 'reconstructed-fill:' + run_id + ':' + str(number)
        intent = OrderIntent(Market.ALPACA_US_EQUITY if definition['market'] == 'us_equity' else Market.CHINA_ASHARE,
            trade.instrument_id, Side(trade.side.upper()), OrderType.MARKET, D(str(trade.quantity)), None, order_id)
        event = OrderEvent(order_id, None, OrderStatus.FILLED, intent.quantity, D(str(trade.price)),
            at.to_pydatetime(), 'replay-trades', order_id, D(str(trade.fee)))
        context = Context(run_id, identity.label, None, currency, source_class, str(out),
            decision_at=decision_at.to_pydatetime() if receipt else None,
            decision=benchmark, fill_history_complete=True)
        analysis = analyze_order(intent, [Observation(event)], context)
        analysis.update(scope='RECONSTRUCTED_SINGLE_FILL_NOT_ORIGINAL_ORDER',
            original_requested_quantity=None, original_cancellations=None, impact='UNKNOWN',
            evidence_status='DATA_LIMITED', linked_decision_receipt=receipt['digest'] if receipt else None)
        analyses.append(analysis)
    fees = sum((a['fee'] for a in analyses), D(0))
    return ReplayReceipts(strategy, account, tuple(analyses), _frame(out / 'rejections.parquet'),
        dict(status='DATA_LIMITED', source=source_class,
             source_kind=definition['data']['source_kind'], run_id=run_id, identity=study['identity'],
             formal_admission=False, net_equity_includes_fees=True, tca_fee=float(fees),
             ledger_fee=float(costs.sum()), fee_residual=float(fees) - float(costs.sum()),
             periods_per_year=definition['evaluation'].get('periods_per_year', 252),
             risk_free_rate=definition['evaluation'].get('risk_free_rate', 0.)))


def replay_surface_binding(output_dir, inputs):
    """Derive surface bounds, sessions and economic identity from pinned inputs."""
    study = _json(Path(output_dir) / 'study.json')
    definition = study['definition']
    for name, digest in study['input_hashes'].items():
        if sha256(Path(inputs[name]).read_bytes()).hexdigest() != digest:
            raise ValueError('immutable input identity mismatch: ' + name)
    market = definition['market']
    if market == 'binance_usdm':
        from .strategy_package_funding import validate_records
        records = validate_records(_json(inputs['events']))
        dates = pd.DatetimeIndex(pd.to_datetime(
            [r['event']['event_time'] for r in records], utc=True)).normalize()
        start, end = dates.min(), dates.max() + pd.Timedelta(days=1)
        expected = pd.date_range(start, end, inclusive='left', freq='D')
        costs = definition['execution']
    else:
        from factorlab.cross_market.calendar import SessionCalendar
        raw = _json(inputs['calendar'])
        calendar = SessionCalendar(pd.DataFrame(raw['sessions']).set_index('date'),
            {'us_equity': 'US', 'china_ashare': 'CN'}[market], raw['timezone'], raw['version'])
        window = definition['window']
        first, last = pd.Timestamp(window['start']), pd.Timestamp(window['end'])
        selected = calendar.schedule.loc[(calendar.schedule.close >= first)
                                         & (calendar.schedule.close <= last)]
        start, end = first.normalize(), last.normalize() + pd.Timedelta(days=1)
        expected = pd.DatetimeIndex(pd.to_datetime(selected.index, utc=True))
        costs = dict(schedule=definition['execution']['schedule'], fees=study['input_hashes']['fees'])
    market_inputs = (['events'] if market == 'binance_usdm' else
        ['bars', 'calendar', 'securities', 'actions', definition['evaluation']['benchmark']])
    economic = dict(market=market, symbols=definition['symbols'], account=definition['account'],
        decision_window=({k: definition['window'][k] for k in ('start', 'end')}
                         if market != 'binance_usdm' else None),
        market_inputs={name: study['input_hashes'][name] for name in market_inputs},
        costs=costs, risk_free_rate=definition['evaluation'].get('risk_free_rate', 0.))
    cost_definition = 'replay-economics:' + sha256(json.dumps(
        economic, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return dict(start=start, end=end, calendar=tuple(expected.strftime('%Y-%m-%d')),
                cost_definition=cost_definition)


def surface_row_from_replay(output_dir, *, candidate, context, inputs):
    """Map a completed generic replay evaluation to an existing P19 SurfaceRow.

    Requires original hash-pinned inputs to verify the market calendar, formal
    half-open civil-date window and economic identity. Obtain cost_definition
    from replay_surface_binding; human labels cannot replace its identity.
    Uses retained net-return metrics without fabricating unavailable statistics.
    Validates dataset, benchmark, annualization and synthetic qualification.
    ``maximum_drawdown``
    is normalized to a nonnegative loss fraction per P19 ``parameter_surface.METRICS``.
    """
    out = Path(output_dir)
    study = _json(out / 'study.json')
    evaluation = _json(out / 'evaluation.json')
    ev_ctx = evaluation['context']
    if (ev_ctx['dataset_id'] != context.dataset_id
            or ev_ctx['benchmark_id'] != context.benchmark_id
            or ev_ctx['periods_per_year'] != context.periods_per_year):
        raise ValueError('replay evaluation context differs from surface context')
    if ev_ctx['source_kind'] == 'SYNTHETIC' and 'SYNTHETIC' not in context.qualification.upper():
        raise ValueError('synthetic replay cannot be relabelled as non-synthetic surface qualification')
    definition = study['definition']
    expected_dataset = definition['data']['source_id'] + ':' + definition['data']['data_version']
    default_ppy = 365 if definition['market'] == 'binance_usdm' else 252
    if (ev_ctx['dataset_id'] != expected_dataset
            or ev_ctx['benchmark_id'] != definition['evaluation']['benchmark']
            or ev_ctx['periods_per_year'] != definition['evaluation'].get('periods_per_year', default_ppy)
            or ev_ctx['risk_free_rate'] != definition['evaluation'].get('risk_free_rate', 0.)
            or ev_ctx['source_kind'] != definition['data']['source_kind']):
        raise ValueError('evaluation identity differs from replay definition')
    binding = replay_surface_binding(out, inputs)
    if (pd.Timestamp(context.start) != binding['start']
            or pd.Timestamp(context.end) != binding['end']):
        raise ValueError('replay evaluation window differs from surface context')
    if context.cost_definition != binding['cost_definition']:
        raise ValueError('replay economic identity differs from surface cost definition')
    daily = pd.DataFrame(evaluation['tables']['daily']['data'])
    dates = pd.DatetimeIndex(pd.to_datetime(daily['date'], utc=True))
    if (dates.has_duplicates or not dates.is_monotonic_increasing
            or not dates.equals(dates.normalize())
            or tuple(dates.strftime('%Y-%m-%d')) != binding['calendar']
            or tuple(ev_ctx['calendar']) != binding['calendar']):
        raise ValueError('replay evaluation calendar differs from complete market calendar')
    if study['sessions'] != (len(dates) if study['definition']['market'] != 'binance_usdm'
                              else len(_json(inputs['events']))):
        raise ValueError('replay session count differs from evaluation window')
    raw = evaluation['metrics']

    def pick(key, *, negate=False):
        item = raw.get(key)
        if item is None:
            return surface_metric(None, 'not supplied by replay evaluation: ' + key)
        if item['status'] != 'OK' or item['value'] is None:
            return MetricValue(None, 'NOT_COMPUTABLE', item.get('reason') or ('unavailable: ' + key))
        value = float(item['value'])
        if negate:
            value = abs(value) if value < 0 else value
        return surface_metric(value)

    aliases = dict(
        net_return=('cumulative_return', False),
        sharpe=('sharpe_ratio', False),
        sortino=('sortino_ratio', False),
        max_drawdown=('maximum_drawdown', True),
        turnover=('portfolio_turnover', False),
        fees=('total_transaction_cost', False),
        transaction_cost=('total_transaction_cost', False),
        fills=('number_of_trades', False),
    )
    metrics = {}
    for name in SURFACE_METRICS:
        if name in aliases:
            src, negate = aliases[name]
            metrics[name] = pick(src, negate=negate)
        else:
            metrics[name] = surface_metric(None, 'not supplied by replay evaluation: ' + name)
    return SurfaceRow(candidate, context, metrics, source_receipt=study['identity'])


def analyze_replays(receipts, *, weights, at, bootstrap_options=None,
                    search: SearchEvidence | None = None, overfitting_options=None,
                    periods_per_year: int | None = None, risk_free_rate: float | None = None):
    """Use existing risk and P19 engines; a replay count is not a search trial count."""
    strategies = tuple(r.strategy for r in receipts)
    accounts = tuple(r.account for r in receipts)
    panel = align_returns(strategies)
    exposures = aggregate_exposures(strategies, accounts, at=at)
    intervals = {s.identity.label: bootstrap_uncertainty(s.returns.to_numpy(), np.mean,
        identity=s.identity.label + ':net_mean', **(bootstrap_options or {})) for s in strategies}
    overfitting = None
    search_status = 'UNAVAILABLE_NO_SEARCH_LEDGER'
    if search is not None:
        if panel.status == 'UNAVAILABLE' or panel.returns.empty:
            search_status = 'UNAVAILABLE_INCOMPARABLE_PANEL'
        else:
            ppys = {r.evidence.get('periods_per_year', 252) for r in receipts}
            rfs = {r.evidence.get('risk_free_rate', 0.) for r in receipts}
            if periods_per_year is None:
                if len(ppys) != 1:
                    raise ValueError('mixed periods_per_year across replays requires explicit periods_per_year')
                periods_per_year = next(iter(ppys))
            if risk_free_rate is None:
                if len(rfs) != 1:
                    raise ValueError('mixed risk_free_rate across replays requires explicit risk_free_rate')
                risk_free_rate = next(iter(rfs))
            wide = panel.returns.copy()
            wide.index = pd.DatetimeIndex(wide.index).tz_localize(None).normalize()
            dataset_ids = sorted({r.evidence['identity'] for r in receipts})
            source_kinds = {r.evidence['source_kind'] for r in receipts}
            context = EvaluationContext(
                dataset_id='strategy_package_replays:' + ','.join(dataset_ids),
                universe_id=search.search_id, label='portfolio_return',
                label_id='aligned_net_daily_return', benchmark_id='none',
                calendar=tuple(wide.index.strftime('%Y-%m-%d')), holding_days=1,
                periods_per_year=periods_per_year, risk_free_rate=risk_free_rate,
                source_kind=('SYNTHETIC' if 'SYNTHETIC' in source_kinds else
                             'HISTORICAL_REUSE' if 'HISTORICAL_REUSE' in source_kinds else
                             'REAL_CANDIDATE'))
            overfitting = evaluate_overfitting(
                ResearchEvaluation(context), 'strategy_package_replay', wide,
                search=search, **(overfitting_options or {}))
            search_status = 'DECLARED'
    return dict(status='DATA_LIMITED', aligned=panel, exposures=exposures,
        diagnostics=diagnose_returns(panel, weights), net_mean_uncertainty=intervals,
        search=search, overfitting=overfitting, search_status=search_status)
