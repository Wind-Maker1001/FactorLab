"""Forward-only StrategyPackage decisions over the existing daily cash engine."""
from __future__ import annotations

from collections import deque
from decimal import Decimal
from hashlib import sha256
import json
import math
import os
from bisect import bisect_right
from pathlib import Path
import re
import time

from factorlab._process_memory import peak_memory_bytes

import pandas as pd

from factorlab.cross_market.adapters import (ActionLedger, ChinaAshareAdapter, DatedFees,
                                            FeePeriod, USEquityAdapter)
from factorlab.cross_market.calendar import SessionCalendar
from factorlab.cross_market.engine import ExecutionEngine
from factorlab.cross_market.identity import DynamicUniverse, IdentityRegistry
from factorlab.evaluation.research import EvaluationContext, ResearchEvaluation
from factorlab.strategies.events import ReferenceUnavailable, validate_event
from factorlab.strategies.loader import LoadedStrategy
from factorlab.strategies.package import manifest_spec, read_package
from factorlab.strategies.protocol import V2


def _utc(value):
    if not isinstance(value, str):
        raise ValueError('UTC ISO timestamp required')
    result = pd.Timestamp(value)
    if result.tzinfo is None or result.utcoffset().total_seconds() != 0:
        raise ValueError('UTC ISO timestamp required')
    return result


def _positive(value, name, maximum=None):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value <= 0 or maximum is not None and value > maximum):
        raise ValueError('invalid ' + name)


def validate_definition(definition):
    """Validate the version-one daily cash research definition; return a JSON copy."""
    d = json.loads(json.dumps(definition, allow_nan=False))
    required = {'schema_version', 'package_id', 'market', 'symbols', 'window', 'account',
                'execution', 'data', 'evaluation', 'output_level'}
    if set(d) != required or type(d['schema_version']) is not int or d['schema_version'] != 1:
        raise ValueError('unsupported replay definition schema')
    if not isinstance(d['package_id'], str) or not re.fullmatch('[0-9a-f]{64}', d['package_id']):
        raise ValueError('immutable package_id must be a lowercase SHA256 identity')
    if d['market'] not in {'us_equity', 'china_ashare'}:
        raise ValueError('unsupported market: Binance funding/grid replay is not implemented')
    if (not isinstance(d['symbols'], list) or not d['symbols']
            or any(not isinstance(s, str) or not s.strip() for s in d['symbols'])
            or len(set(d['symbols'])) != len(d['symbols'])):
        raise ValueError('unique nonempty symbols required')
    if set(d['window']) != {'start', 'end', 'warmup_start'}:
        raise ValueError('window requires start, end, warmup_start')
    start, end, warmup = (_utc(d['window'][k]) for k in ('start', 'end', 'warmup_start'))
    if not warmup <= start < end:
        raise ValueError('window must satisfy warmup_start <= start < end')
    currency = {'us_equity': 'USD', 'china_ashare': 'CNY'}[d['market']]
    if set(d['account']) != {'initial_cash', 'currency'} or d['account']['currency'] != currency:
        raise ValueError('cash account currency must match market')
    _positive(d['account']['initial_cash'], 'initial_cash')
    if (set(d['execution']) != {'schedule', 'gross_cap'}
            or d['execution']['schedule'] != 'previous_close_next_open'):
        raise ValueError('unsupported execution schedule; previous_close_next_open required')
    _positive(d['execution']['gross_cap'], 'gross_cap', 1)
    if (set(d['data']) != {'source_kind', 'source_id', 'data_version'}
            or d['data']['source_kind'] not in {'SYNTHETIC', 'REAL_CANDIDATE', 'HISTORICAL_REUSE'}
            or any(not isinstance(d['data'][k], str) or not d['data'][k].strip()
                   for k in ('source_id', 'data_version'))):
        raise ValueError('explicit data provenance required')
    e = d['evaluation']
    if (not {'benchmark'} <= set(e) or set(e) - {'benchmark', 'periods_per_year', 'risk_free_rate'}
            or not isinstance(e['benchmark'], str) or not e['benchmark'].strip()):
        raise ValueError('evaluation requires a benchmark logical input')
    if type(e.get('periods_per_year', 252)) is not int or e.get('periods_per_year', 252) < 1:
        raise ValueError('positive integer periods_per_year required')
    rate = e.get('risk_free_rate', 0.)
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not math.isfinite(rate) or rate <= -1:
        raise ValueError('invalid risk_free_rate')
    if d['output_level'] not in {'summary', 'standard', 'full'}:
        raise ValueError('unsupported output_level')
    return d


def _load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _frame(path):
    path = Path(path)
    return pd.read_parquet(path) if path.suffix == '.parquet' else pd.DataFrame(_load(path))


def _plain(value):
    if isinstance(value, (pd.Timestamp, Decimal)):
        return str(value)
    raise TypeError(type(value).__name__)


def _encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False, default=_plain)


def _identity(value):
    return sha256(_encoded(value).encode()).hexdigest()


def _save(path, value):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(_encoded(value) + '\n', encoding='utf-8')
    temporary.replace(path)


def _capabilities(spec, definition, calendar, calendar_id):
    market = {'us_equity': 'ALPACA_US_EQUITY', 'china_ashare': 'CHINA_ASHARE'}[definition['market']]
    if spec.market != market:
        raise ValueError('unsupported market capability: package market differs from cash replay market')
    if spec.symbols != definition['symbols']:
        raise ValueError('package symbols differ from replay symbols')
    if spec.decision_kind not in {'target_weight', 'target_weights'}:
        raise ValueError('unsupported decision capability: only long-only target weights; no grid/order matching')
    if spec.data['data_types'] != ['closed_bar']:
        raise ValueError('unsupported observation capability: daily closed_bar only; funding unsupported')
    if (spec.schedule['kind'] != 'calendar' or spec.schedule['event'] != 'close'
            or spec.schedule['timezone'] != calendar.timezone
            or spec.schedule['calendar_id'] != calendar_id):
        raise ValueError('unsupported schedule capability: bound calendar close required')
    if spec.execution['shorting'] or spec.capital['currency'] != definition['account']['currency']:
        raise ValueError('unsupported market capability: fully funded long-only cash required')
    if (spec.execution['order_types'] != ['MARKET'] or spec.execution['time_in_force'] != ['DAY']
            or spec.execution['fractional_quantities'] or spec.execution['reduce_only']):
        raise ValueError('unsupported execution capability: whole-share MARKET DAY targets required')
    if spec.capital['requested'] > Decimal(str(definition['account']['initial_cash'])):
        raise ValueError('requested capital exceeds initial cash')
    for streams in spec.data.get('references', {}).values():
        if set(streams) - {'closed_bar', 'feature', 'prediction'}:
            raise ValueError('unsupported reference capability: funding/quote streams unsupported')


def run_replay(release_dir, definition, inputs, output_dir, *, persistent_worker=True):
    """Replay a pinned V2 release; resume durable decisions by reconstructing engine state.

    Logical inputs are immutable JSON/parquet paths. A checkpoint binds all input
    bytes and the complete definition; committed decisions are not invoked again.

    Daily turnover is gross traded notional (buys plus sells, without halving)
    divided by opening equity: prior-session normalized NAV times initial cash,
    with normalized NAV one before the first session. Portfolio turnover sums
    these daily ratios over the evaluation window.
    """
    started = time.perf_counter()
    d = validate_definition(definition)
    required = {'bars', 'calendar', 'securities', 'fees', 'actions', d['evaluation']['benchmark']}
    optional = {'reference_observations', 'prediction_definition'}
    historical_reuse = d['data']['source_kind'] == 'HISTORICAL_REUSE'
    if historical_reuse:
        required.add('historical_provenance')
    receipt_inputs = {name for name in inputs if name.startswith('prediction_receipt_')}
    if not required <= set(inputs) or set(inputs) - required - optional - receipt_inputs:
        raise ValueError('invalid logical replay inputs')
    if receipt_inputs and 'prediction_definition' not in inputs:
        raise ValueError('prediction receipt inputs require a pinned admission definition')
    input_hashes = {name: sha256(Path(path).read_bytes()).hexdigest() for name, path in inputs.items()}
    package_started = time.perf_counter()
    manifest, _ = read_package(release_dir)
    package_validation_seconds = time.perf_counter() - package_started
    if manifest['package_id'] != d['package_id'] or manifest['interface'] != V2:
        raise ValueError('pinned V2 StrategyPackage required')
    c = _load(inputs['calendar'])
    schedule = pd.DataFrame(c['sessions']).set_index('date')
    market = {'us_equity': 'US', 'china_ashare': 'CN'}[d['market']]
    if c['market'] != market:
        raise ValueError('calendar market mismatch')
    calendar = SessionCalendar(schedule, market, c['timezone'], c['version'])
    spec = manifest_spec(manifest)
    _capabilities(spec, d, calendar, c.get('calendar_id', c['version']))
    bars = _frame(inputs['bars'])
    bars['date'] = pd.to_datetime(bars.date)
    if historical_reuse:
        from .historical_reuse import project_clocks, validate_provenance
        validate_provenance(_load(inputs['historical_provenance']), d['data'])
        bars = project_clocks(bars, 'bars', calendar)
    if d['data']['source_kind'] == 'REAL_CANDIDATE' and 'available_at' not in bars:
        raise ValueError('REAL_CANDIDATE bars require explicit point-in-time available_at')
    if 'available_at' in bars:
        bars['available_at'] = [_utc(str(value)) for value in bars.available_at]
    if bars.date.dt.tz is not None or not bars.date.eq(bars.date.dt.normalize()).all():
        raise ValueError('bars require timezone-naive civil session labels')
    if set(bars.instrument_id) != set(d['symbols']):
        raise ValueError('bar symbols differ from pinned symbols')
    if bars.duplicated(['date', 'instrument_id']).any():
        raise ValueError('duplicate bars')
    for column in ('raw_open', 'raw_close'):
        if not pd.to_numeric(bars[column], errors='raise').map(lambda x: math.isfinite(x) and x > 0).all():
            raise ValueError('positive finite raw prices required')
    securities = _frame(inputs['securities'])
    if historical_reuse:
        securities = project_clocks(securities, 'securities', calendar)
    registry = IdentityRegistry(securities)
    universe = DynamicUniverse(registry, market, 'STRATEGY_PACKAGE_REPLAY')
    fees_data = _load(inputs['fees'])
    fees = DatedFees([FeePeriod(**period) for period in fees_data['periods']], fees_data['version'])
    a = _load(inputs['actions'])
    action_columns = ActionLedger.COLUMNS + (['replay_available_at'] if historical_reuse else [])
    action_frame = pd.DataFrame(a['events'], columns=action_columns if not a['events'] else None)
    if historical_reuse:
        action_frame = project_clocks(action_frame, 'actions', calendar)
    actions = ActionLedger(action_frame,
                           coverage_start=a['coverage_start'], coverage_end=a['coverage_end'],
                           instrument_ids=a['instrument_ids'], version=a['version'])
    adapter = (USEquityAdapter(calendar, universe, actions, fees) if market == 'US'
               else ChinaAshareAdapter(calendar, universe, actions, fees))
    start, end, warmup = (_utc(d['window'][k]) for k in ('start', 'end', 'warmup_start'))
    sessions = calendar.schedule.loc[(calendar.schedule.close >= start) & (calendar.schedule.close <= end)]
    warm_sessions = calendar.schedule.loc[(calendar.schedule.close >= warmup) & (calendar.schedule.close < start)]
    if sessions.empty:
        raise ValueError('empty replay window')
    if len(warm_sessions) < spec.data.get('warmup_bars', 0):
        raise ValueError('insufficient declared warmup sessions')
    if not warm_sessions.empty and not spec.data['historical_observations']:
        raise ValueError('package does not support historical warmup')
    selected = warm_sessions.index.append(sessions.index)
    groups = {day: frame.set_index('instrument_id') for day, frame in bars.groupby('date')}
    for day in selected:
        if day not in groups or set(groups[day].index) != set(d['symbols']):
            raise ValueError('complete bar cross-section required for every replay session')
    references = _load(inputs['reference_observations']) if 'reference_observations' in inputs else {}
    model_references = None
    receipt_prediction_streams = set()
    if 'prediction_definition' in inputs:
        from factorlab.models.rolling import RollingDefinition
        from factorlab.research.strategy_package_models import ReceiptInput, assemble_model_references
        admission = _load(inputs['prediction_definition'])
        if set(admission) != {'rolling', 'receipts'}:
            raise ValueError('prediction definition requires rolling and pinned receipts only')
        names = [item['input'] for item in admission['receipts']]
        if len(set(names)) != len(names) or set(names) != receipt_inputs:
            raise ValueError('prediction receipt bindings differ from named inputs')
        candidates = []
        for item in admission['receipts']:
            if set(item) != {'input', 'receipt_id', 'model_identity'}:
                raise ValueError('prediction receipt requires input, receipt_id and model_identity')
            candidates.append(ReceiptInput(path=str(inputs[item['input']]), receipt_id=item['receipt_id'],
                                           model_identity=item['model_identity']))
        prediction_symbols = [symbol for symbol, streams in spec.data.get('references', {}).items()
                              if 'prediction' in streams]
        max_pred_history = max(
            (streams['prediction']['history_limit'] for streams in spec.data.get('references', {}).values()
             if 'prediction' in streams), default=1)
        pre_sessions = (calendar.schedule.loc[calendar.schedule.index < selected[0]].index[-(max_pred_history - 1):]
                        if max_pred_history > 1 else selected[:0])
        admission_sessions = pre_sessions.append(selected)
        decisions = pd.DataFrame([dict(date=str(day.date()), decision_at=calendar.at(day, 'close'))
                                  for day in admission_sessions])
        expected = pd.DataFrame([dict(date=str(day.date()), symbol=symbol)
                                 for day in admission_sessions for symbol in prediction_symbols])
        model_references = assemble_model_references(tuple(candidates),
            definition=RollingDefinition(**admission['rolling']), decisions=decisions,
            expected_universe=expected, effective_at=None)
        for symbol, streams in model_references.references.items():
            dest = references.setdefault(symbol, {})
            if set(dest) & set(streams):
                raise ValueError('manual and receipt-based prediction references overlap')
            for kind, observations in streams.items():
                source = spec.data['references'][symbol][kind]['source']
                dest[kind] = [dict(observation, source=source) for observation in observations]
                receipt_prediction_streams.add((symbol, kind))
    if set(references) != set(spec.data.get('references', {})):
        raise ValueError('reference inputs differ from package declaration')
    reference_index = {}
    receipt_prediction_index = {}
    for symbol, streams in spec.data.get('references', {}).items():
        for kind in streams:
            rows = references[symbol].get(kind, [])
            for row in rows:
                observed, effective = _utc(row['observed_at']), _utc(row['effective_at'])
                if observed < effective:
                    raise ValueError('reference observed_at precedes effective_at')
            if (symbol, kind) in receipt_prediction_streams:
                rows = sorted(rows, key=lambda r: (r['payload']['date'], _utc(r['observed_at']), _utc(r['effective_at'])))
                by_target = {}
                for row in rows:
                    target_date = row['payload']['date']
                    if target_date in by_target:
                        raise ValueError('duplicate admitted prediction for target session: ' + symbol + '/' + target_date)
                    by_target[target_date] = row
                receipt_prediction_index[symbol, kind] = (rows, by_target)
            else:
                rows = sorted(rows, key=(lambda r: _utc(r['effective_at'])) if kind == 'closed_bar'
                              else (lambda r: (_utc(r['observed_at']), _utc(r['effective_at']))))
                times = [_utc(row['observed_at']) for row in rows]
                if times != sorted(times):
                    raise ValueError('reference revisions require monotonically observed effective history')
                reference_index[symbol, kind] = (times, rows)
    binding = dict(market=spec.market, account_id=spec.account_id,
                   strategy_id=spec.strategy_id, instance_id='research-' + d['package_id'][:24],
                   allocation_id='research-cash')
    identity = _identity(dict(definition=d, inputs=input_hashes, binding=manifest))
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    checkpoint_path = out / 'checkpoint.json'
    checkpoint = _load(checkpoint_path) if checkpoint_path.exists() else dict(schema_version=1, identity=identity, committed_count=0)
    if checkpoint.get('schema_version') != 1 or checkpoint.get('identity') != identity:
        raise ValueError('checkpoint definition/package/input identity mismatch')
    journal_path = out / 'decision_receipts.jsonl'
    committed = []
    if checkpoint_path.exists():
        with journal_path.open('r+b') as journal:
            for _ in range(checkpoint['committed_count']):
                line = journal.readline()
                if not line.endswith(b'\n'):
                    raise ValueError('checkpoint receipt journal truncated')
                committed.append(json.loads(line))
            # Only checkpoint-published receipts are committed. Discard an
            # unpublished append, including a torn final record after a crash.
            journal.truncate(journal.tell())
            journal.flush()
            os.fsync(journal.fileno())
    else:
        with journal_path.open('wb') as journal:
            journal.flush()
            os.fsync(journal.fileno())
        _save(checkpoint_path, checkpoint)
    if checkpoint['committed_count'] and committed[checkpoint['committed_count'] - 1]['digest'] != checkpoint['tail_digest']:
        raise ValueError('checkpoint receipt tail mismatch')
    _save(out / 'definition.json', d)
    if model_references is not None:
        # Persist candidate exclusions and explicit coverage gaps before replay so
        # fail-closed coverage gaps still leave complete admission audit artifacts.
        model_references.rolling.candidates.to_parquet(out / 'prediction_candidates.parquet', index=False)
        model_references.rolling.coverage.to_parquet(out / 'prediction_coverage.parquet', index=False)
    state, receipts, events = {}, [], []
    history = {symbol: deque(maxlen=spec.data['history_limit']) for symbol in spec.symbols}
    engine = ExecutionEngine(adapter, d['account']['initial_cash'])
    load_started = time.perf_counter()
    strategy = LoadedStrategy.from_strategy_package(release_dir, trusted=True, persistent=persistent_worker)
    cold_load_seconds = time.perf_counter() - load_started
    worker_receipts = [strategy.last_worker_receipt]
    decision_seconds = []
    stage_seconds = dict(event_preparation=0., checkpoint_publication=0., decision_callback=0.)
    preparation_seconds = load_started - started - package_validation_seconds
    trade_cursor = 0

    def decide(day, projection, historical):
        nonlocal state, trade_cursor
        callback_started = time.perf_counter()
        timestamp = calendar.at(day, 'close').isoformat()
        symbols = {}
        for symbol in spec.symbols:
            row = groups[day].loc[symbol]
            payload = dict(symbol=symbol, open=float(row.raw_open), close=float(row.raw_close),
                           raw_open=float(row.raw_open), raw_close=float(row.raw_close),
                           price_basis='raw', interval_seconds=86400)
            for field in ('high', 'low', 'volume', 'quote_volume', 'trade_count'):
                source = 'raw_' + field if 'raw_' + field in row.index else field
                if source in row.index and pd.notna(row[source]):
                    payload[field] = float(row[source])
            if set(spec.data.get('required_bar_fields', [])) - set(payload):
                raise ValueError('declared bar fields unavailable')
            observed = row.get('available_at', timestamp)
            observation = dict(observed_at=_utc(str(observed)), effective_at=_utc(timestamp),
                               source=d['data']['source_id'], payload=payload)
            history[symbol].append(observation)
            symbols[symbol] = dict(watermark=timestamp, observations={'closed_bar': observation},
                                   history={'closed_bar': list(history[symbol])})
        reference_context = {}
        day_str = str(day.date())
        decision_clock = _utc(timestamp)
        for symbol, streams in spec.data.get('references', {}).items():
            histories, observations = {}, {}
            for kind, requirement in streams.items():
                if (symbol, kind) in receipt_prediction_index:
                    ordered_rows, by_target = receipt_prediction_index[symbol, kind]
                    current = by_target.get(day_str)
                    if current is None or _utc(current['observed_at']) > decision_clock:
                        raise ReferenceUnavailable(
                            'missing admitted prediction for target session: ' + symbol + '/' + day_str)
                    eligible_history = [
                        r for r in ordered_rows
                        if r['payload']['date'] <= day_str and _utc(r['observed_at']) <= decision_clock
                    ]
                    window = eligible_history[-requirement['history_limit']:]
                    if len(window) != requirement['history_limit'] or window[-1]['payload']['date'] != day_str:
                        raise ReferenceUnavailable('incomplete causal prediction history: ' + symbol + '/' + day_str)
                else:
                    times, candidates = reference_index[symbol, kind]
                    stop = bisect_right(times, decision_clock)
                    window = candidates[max(0, stop - requirement['history_limit']):stop]
                    if len(window) != requirement['history_limit']:
                        raise ReferenceUnavailable('incomplete causal reference history: ' + symbol + '/' + kind)
                if kind in {'feature', 'prediction'}:
                    for r in window:
                        if not {'provenance', 'known_at'} <= set(r['payload']):
                            raise ValueError('feature/prediction requires provenance and known_at')
                        if _utc(r['payload']['known_at']) > _utc(r['observed_at']):
                            raise ValueError('reference known_at exceeds observation time')
                window = [dict(r, observed_at=_utc(r['observed_at']), effective_at=_utc(r['effective_at']))
                          for r in window]
                histories[kind], observations[kind] = window, window[-1]
            reference_context[symbol] = dict(watermark=timestamp, history=histories, observations=observations)
        positions = {symbol: dict(quantity=engine.quantity(symbol), cost_basis=engine.cost_basis(symbol),
                     sellable_quantity=sum(l['quantity'] for l in engine.lots.get(symbol, [])
                                           if adapter.rules.can_sell(l['date'], day))) for symbol in spec.symbols}
        equity = projection['nav'] * engine.initial_cash
        fills = [dict(fill, date=str(fill['date'].date())) for fill in engine.trades[trade_cursor:]]
        trade_cursor = len(engine.trades)
        account = dict(projection, market=spec.market, account_id=spec.account_id,
                       equity=equity, positions=positions, cash=engine.cash,
                       available_cash=engine.available_cash(),
                       settled_cash=engine.cash - sum(p['amount'] for p in engine.pending),
                       pending_settlements=[dict(due=str(p['due'].date()), amount=p['amount']) for p in engine.pending])
        event = dict(protocol=V2, binding=binding, event_id='close:' + timestamp,
                     event_time=_utc(timestamp), data_type='closed_bar', historical=historical,
                     account=account, allocation=dict(currency=adapter.currency, equity=equity,
                     initial_cash=engine.initial_cash, capital=engine.initial_cash,
                     market=spec.market, account_id=spec.account_id, allocation_id=binding['allocation_id'],
                     cash=engine.cash, positions=positions, gross_cap=d['execution']['gross_cap'],
                     available_cash=engine.available_cash(), last_fills=fills), symbols=symbols,
                     references=reference_context, context=dict(package_id=d['package_id'],
                     simulation=True, execution_schedule='previous_close_next_open', last_fills=fills))
        validate_event(event, spec)
        event_hash = _identity(event)
        previous = _identity(state)
        index = len(receipts)
        stage_seconds['event_preparation'] += time.perf_counter() - callback_started
        if index < len(committed):
            receipt = committed[index]
            if receipt['event_hash'] != event_hash or receipt['previous_state'] != previous:
                raise ValueError('checkpoint causal event/state mismatch')
            result = receipt['decision']
            if receipt['digest'] != _identity({k: v for k, v in receipt.items() if k != 'digest'}):
                raise ValueError('checkpoint receipt digest mismatch')
        else:
            decision_started = time.perf_counter()
            decision = strategy.decide(event, state)
            decision_seconds.append(time.perf_counter() - decision_started)
            worker_receipts.append(strategy.last_worker_receipt)
            result = dict(kind=decision.kind, targets={s: str(w) for s, w in decision.targets.items()}, state=decision.state)
            receipt = dict(event_hash=event_hash, previous_state=previous, event_id=event['event_id'],
                           historical=historical, decision=result)
            receipt['digest'] = _identity(receipt)
        if result['kind'] not in {'target_weight', 'target_weights'}:
            raise ValueError('unsupported resumed decision kind')
        weights = {s: float(Decimal(w)) for s, w in result['targets'].items()}
        if weights and set(weights) != set(spec.symbols):
            raise ValueError('unsupported partial-target capability: declare every symbol or empty HOLD')
        if (set(weights) - set(spec.symbols) or any(not math.isfinite(w) or w < 0 for w in weights.values())
                or sum(weights.values()) > d['execution']['gross_cap'] + 1e-10):
            raise ValueError('decision exceeds long-only gross_cap')
        if historical and weights:
            raise ValueError('historical observation cannot propose execution')
        state = result['state']
        receipts.append(receipt)
        if d['output_level'] == 'full':
            events.append(event)
        if index >= len(committed):
            checkpoint_started = time.perf_counter()
            with journal_path.open('a', encoding='utf-8') as journal:
                journal.write(_encoded(receipt) + '\n')
                journal.flush()
                os.fsync(journal.fileno())
            _save(checkpoint_path, dict(schema_version=1, identity=identity,
                                       committed_count=len(receipts), tail_digest=receipt['digest']))
            stage_seconds['checkpoint_publication'] += time.perf_counter() - checkpoint_started
        stage_seconds['decision_callback'] += time.perf_counter() - callback_started
        return None if historical or not weights else weights

    execution_started = time.perf_counter()
    try:
        for day in warm_sessions.index:
            decide(day, dict(nav=1., cash=engine.cash, available_cash=engine.available_cash(),
                   unsettled_cash=0., dividend_receivable=0., currency=adapter.currency), True)
        result = engine.run(bars, pd.DataFrame(columns=['date', 'instrument_id', 'target_weight']),
                            sessions.index[0], sessions.index[-1],
                            on_close=lambda owner, day, projection: decide(day, projection, False))
    finally:
        strategy.close()
    execution_seconds = time.perf_counter() - execution_started
    evaluation_started = time.perf_counter()
    if len(receipts) != len(committed) and len(committed) > len(receipts):
        raise ValueError('checkpoint contains events beyond replay window')
    benchmark = _frame(inputs[d['evaluation']['benchmark']])
    benchmark['date'] = pd.to_datetime(benchmark.date)
    if (benchmark.date.duplicated().any() or not benchmark.date.is_monotonic_increasing
            or benchmark.date.dt.tz is not None
            or not benchmark.date.eq(benchmark.date.dt.normalize()).all()
            or not benchmark.benchmark_nav.map(lambda v: math.isfinite(v) and v > 0).all()):
        raise ValueError('benchmark requires ordered unique session dates and positive finite NAV')
    benchmark['benchmark_return'] = benchmark.benchmark_nav.pct_change(fill_method=None)
    benchmark.iloc[0, benchmark.columns.get_loc('benchmark_return')] = benchmark.benchmark_nav.iloc[0] - 1
    nav = result.nav[['date', 'nav']].rename(columns={'nav': 'strategy_nav'}).merge(
        benchmark[['date', 'benchmark_return']], on='date', how='left', validate='one_to_one')
    nav['benchmark_nav'] = (1 + nav.benchmark_return).cumprod()
    nav['strategy_return'] = nav.strategy_nav.pct_change(fill_method=None)
    nav.loc[0, 'strategy_return'] = nav.loc[0, 'strategy_nav'] - 1
    context = EvaluationContext(dataset_id=d['data']['source_id'] + ':' + d['data']['data_version'],
        universe_id=_identity(d['symbols']), label='portfolio_return', label_id='daily_cash_total_return',
        benchmark_id=d['evaluation']['benchmark'], calendar=tuple(nav.date.dt.strftime('%Y-%m-%d')),
        holding_days=1, periods_per_year=d['evaluation'].get('periods_per_year', 252),
        risk_free_rate=d['evaluation'].get('risk_free_rate', 0.), source_kind=d['data']['source_kind'])
    fills = pd.DataFrame(result.trades, columns=['date', 'instrument_id', 'side', 'quantity', 'price', 'fee']).astype({
        'date': 'datetime64[ns]', 'instrument_id': 'object', 'side': 'object',
        'quantity': 'float64', 'price': 'float64', 'fee': 'float64',
    })
    fills = fills.rename(columns={'date': 'execution_date', 'instrument_id': 'symbol',
                                  'quantity': 'executed_shares', 'price': 'execution_price',
                                  'fee': 'transaction_cost'})
    fills['trade_notional'] = fills.executed_shares * fills.execution_price
    costs = fills.groupby('execution_date').transaction_cost.sum()
    nav['transaction_cost'] = nav.date.map(costs).fillna(0.)
    nav['turnover'] = (nav.date.map(fills.groupby('execution_date').trade_notional.sum()).fillna(0.)
                       / (nav.strategy_nav.shift(1, fill_value=1.) * engine.initial_cash))
    held = result.positions.groupby('date').instrument_id.nunique() if not result.positions.empty else pd.Series(dtype=float)
    nav['holdings'] = nav.date.map(held).fillna(0.)
    evaluation = ResearchEvaluation(context).portfolio('strategy_package_replay', nav, trades=fills,
        turnover_convention='SUM_BUY_PLUS_SELL_OVER_PRIOR_NAV')
    _save(out / 'evaluation.json', evaluation.to_dict())
    summary = dict(schema_version=1, workload='strategy_package_replay', definition=d,
                   package_id=d['package_id'], identity=identity, input_hashes=input_hashes,
                   sessions=len(result.nav), decisions=len(receipts), warmup_decisions=len(warm_sessions),
                   final_nav=float(result.nav.iloc[-1]['nav']), final_cash=engine.cash,
                   final_available_cash=engine.available_cash(), trades=len(result.trades),
                   rejections=len(result.rejections), metrics=evaluation.to_dict()['metrics'],
                   return_definition=result.return_definition,
                   evidence=['NO LIVE MONEY', 'PIT_UNVERIFIED', 'HFQ_UNVERIFIED', 'FORMAL_ADMISSION_BLOCKED'],
                   execution_scope='daily core-session cash simulation; not finance parity')
    def memory_peaks(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {'peak_working_set_bytes', 'peak_rss_bytes'} and isinstance(item, int):
                    yield item
                else:
                    yield from memory_peaks(item)
        elif isinstance(value, list):
            for item in value:
                yield from memory_peaks(item)

    worker_stages = {}
    spawn_seconds = 0.
    for receipt in worker_receipts:
        if receipt is None:
            continue
        spawn_seconds += (receipt['spawned_monotonic_ns'] - receipt['spawn_requested_monotonic_ns']) / 1e9
        for stage in (receipt.get('telemetry') or {}).get('stages', []):
            worker_stages[stage['name']] = worker_stages.get(stage['name'], 0.) + stage['duration_ns'] / 1e9
    summary['performance'] = dict(
        worker_mode='persistent_research_worker' if persistent_worker else 'one_shot_worker',
        stages_seconds=dict(package_validation=package_validation_seconds,
            input_preparation=preparation_seconds, loader=cold_load_seconds,
            worker_process_spawn=spawn_seconds, worker_reported=worker_stages,
            decision_roundtrips=sum(decision_seconds), event_preparation=stage_seconds['event_preparation'],
            checkpoint_publication=stage_seconds['checkpoint_publication'],
            account_execution=execution_seconds - stage_seconds['decision_callback'],
            evaluation=time.perf_counter() - evaluation_started),
        elapsed_seconds=time.perf_counter() - started, cold_load_seconds=cold_load_seconds,
        first_decision_seconds=decision_seconds[0] if decision_seconds else None,
        new_worker_decisions=len(decision_seconds), resumed_decisions=len(committed),
        host_lifetime_peak_memory_bytes=peak_memory_bytes(),
        worker_max_process_peak_memory_bytes=max(memory_peaks(worker_receipts), default=None),
        memory_scope='host process lifetime peak and maximum isolated-worker process peak; not aggregate machine memory')
    if model_references is not None:
        summary['prediction_admission'] = dict(mode=admission['rolling'].get('mode', 'causal_live'),
            receipt_ids=[item['receipt_id'] for item in admission['receipts']],
            independent_prospective_evidence=False)
    _save(out / 'worker_receipts.json', worker_receipts)
    _save(out / 'study.json', summary)
    if d['output_level'] in {'standard', 'full'}:
        for name in ('nav', 'trades', 'positions', 'rejections', 'actions', 'execution_audit'):
            getattr(result, name).to_parquet(out / (name + '.parquet'), index=False)
        _save(out / 'decisions.json', receipts)
    if d['output_level'] == 'full':
        _save(out / 'events.json', events)
    return summary
