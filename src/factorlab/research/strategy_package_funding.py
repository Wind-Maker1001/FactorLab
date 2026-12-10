"""Bounded historical V2 replay on the existing injected-quote USD-M account."""
from contextlib import closing
from dataclasses import asdict
from decimal import Decimal as D
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import time

import pandas as pd

from factorlab._process_memory import peak_memory_bytes

from factorlab.strategies.events import validate_event
from factorlab.strategies.loader import LoadedStrategy
from factorlab.strategies.package import manifest_spec, read_package
from factorlab.strategies.protocol import V2
from factorlab.trading.contracts import FundingEvent, Market
from factorlab.trading.control import RiskLimits, TradingController
from factorlab.trading.paper import Instrument, PaperBroker, Quote
from factorlab.trading.paper_strategy_execution import PaperStrategyExecution
from factorlab.trading.storage import PaperStore
from .strategy_package_replay import _identity, _load, _save, _utc


SIMULATION = 'injected_quote_full_fill_unlevered_usdm'


def dumps(value):
    return json.dumps(value, default=str, allow_nan=False)


def validate_definition(definition):
    """Admit only the existing unlevered full-fill paper contract, not a matcher."""
    required = {'schema_version', 'package_id', 'market', 'symbols', 'account',
                'execution', 'data', 'evaluation', 'output_level'}
    if set(definition) != required or definition['schema_version'] != 1:
        raise ValueError('invalid USD-M research definition')
    if definition['market'] != 'binance_usdm':
        raise ValueError('USD-M market required')
    if definition['execution'].get('simulation') != SIMULATION:
        raise ValueError('explicit injected-quote full-fill USD-M contract required')
    if set(definition['execution']) != {'simulation', 'steps', 'fee_rate'}:
        raise ValueError('USD-M execution requires explicit steps and fee rate')
    if set(definition['execution']['steps']) != set(definition['symbols']):
        raise ValueError('quantity steps must cover the trading symbols')
    if definition['account']['currency'] != 'USDT' or D(str(definition['account']['initial_cash'])) <= 0:
        raise ValueError('positive USDT collateral required')
    if not 0 <= D(str(definition['execution']['fee_rate'])) < 1:
        raise ValueError('invalid trading fee rate')
    if (set(definition['data']) != {'source_kind', 'source_id', 'data_version'}
            or definition['data']['source_kind'] not in {'SYNTHETIC', 'REAL_CANDIDATE'}
            or any(not isinstance(definition['data'][k], str) or not definition['data'][k].strip()
                   for k in ('source_id', 'data_version'))):
        raise ValueError('explicit research data provenance required')
    e = definition['evaluation']
    if (not isinstance(e, dict) or not {'benchmark'} <= set(e)
            or set(e) - {'benchmark', 'periods_per_year', 'risk_free_rate'}
            or not isinstance(e['benchmark'], str) or not e['benchmark'].strip()):
        raise ValueError('explicit USD-M evaluation contract required')
    if e['benchmark'] != 'cash':
        raise ValueError('USD-M replay supports only the explicit cash benchmark')
    ppy = e.get('periods_per_year', 365)
    if type(ppy) is not int or ppy < 1:
        raise ValueError('positive integer periods_per_year required')
    rf = e.get('risk_free_rate', 0.)
    if isinstance(rf, bool) or not isinstance(rf, (int, float)) or not math.isfinite(rf) or rf <= -1:
        raise ValueError('invalid risk_free_rate')
    if definition['output_level'] not in {'summary', 'standard', 'full'}:
        raise ValueError('invalid output level')
    return definition


def validate_records(records):
    """Reject warmup before account creation, recovery or strategy execution."""
    if not isinstance(records, list) or not records:
        raise ValueError('USD-M events input must be a nonempty event list')
    if any(record['event'].get('historical', False) for record in records):
        raise ValueError('USD-M historical=True warmup is unsupported by this replay contract')
    days = sorted({_utc(record['event']['event_time']).date() for record in records})
    if len(days) != (days[-1] - days[0]).days + 1:
        raise ValueError('USD-M daily evaluation requires quotes on every UTC calendar day; sparse dates unsupported')
    return records


def run_funding_replay(release, definition, inputs, output_dir, *, persistent_worker=True):
    """Consume causal V2 events and explicit quotes; do not infer intrabar fills.

    Each input record contains event, quotes and settlements. Settlements contain
    symbol, event_id, event_time, rate and mark_price; their hypothetical payment
    is computed from inventory held before that record's decision. They are not
    exchange confirmations or prospective funding forecasts.
    """
    d = validate_definition(definition)
    if set(inputs) != {'events'}:
        raise ValueError('USD-M replay requires one explicit events artifact')
    manifest, _ = read_package(release)
    spec = manifest_spec(manifest)
    if (manifest['package_id'] != d['package_id'] or manifest['interface'] != V2
            or spec.market != 'BINANCE_USDM' or spec.symbols != d['symbols']):
        raise ValueError('USD-M package identity mismatch')
    if spec.data.get('references'):
        raise ValueError('USD-M reference receipt admission is not implemented')
    records = validate_records(_load(inputs['events']))
    times = [_utc(row['event']['event_time']) for row in records]
    if not times or times != sorted(set(times)):
        raise ValueError('nonempty strictly ordered event clocks required')
    if len({row['event']['event_id'] for row in records}) != len(records):
        raise ValueError('unique event identities required')
    started = time.perf_counter()
    input_hashes = {'events': sha256(Path(inputs['events']).read_bytes()).hexdigest()}
    identity = _identity(dict(definition=d, inputs=input_hashes))
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / 'checkpoint.json'
    restoring = path.exists()
    checkpoint = _load(path) if restoring else dict(identity=identity, state={}, committed_count=0)
    if checkpoint['identity'] != identity:
        raise ValueError('USD-M checkpoint identity mismatch')
    rows, receipts, full_events = [], [], []
    capture_full = d['output_level'] == 'full'
    journal_path = out / 'decision_receipts.jsonl'
    if restoring:
        with journal_path.open('r+b') as journal:
            for _ in range(checkpoint['committed_count']):
                line = journal.readline()
                if not line.endswith(b'\n'):
                    raise ValueError('USD-M committed journal truncated')
                entry = json.loads(line)
                rows.append(entry['row'])
                receipts.append(entry['receipt'])
                if capture_full:
                    if 'event' not in entry:
                        raise ValueError('USD-M committed journal missing full event audit')
                    full_events.append(entry['event'])
            journal.truncate(journal.tell())
            journal.flush()
            os.fsync(journal.fileno())
    else:
        with journal_path.open('wb') as journal:
            journal.flush()
            os.fsync(journal.fileno())
        _save(path, checkpoint)
    binding = dict(market=spec.market, account_id=spec.account_id, strategy_id=spec.strategy_id,
                   instance_id=identity, allocation_id='research:' + identity)
    capital = D(str(d['account']['initial_cash']))
    now = times[len(rows)] if len(rows) < len(times) else times[-1]
    store = PaperStore(str(out / 'account.sqlite'))
    broker = PaperBroker(Market.BINANCE_USDM, spec.account_id,
        tuple(Instrument(symbol, 'USDT') for symbol in spec.symbols), {'USDT': capital},
        fee_rate=D(str(d['execution']['fee_rate'])))
    controller = TradingController(broker, store, clock=lambda: now,
        limits=RiskLimits(capital * 2, capital * 2, capital * 2, max(100, len(spec.symbols) * 4)))
    if restoring:
        # Local paper store restart marks reconciled=False until explicit local reconcile.
        controller.reconcile()
    current_quotes = []
    execution = PaperStrategyExecution(controller, binding=binding,
        steps={s: D(str(v)) for s, v in d['execution']['steps'].items()},
        capital_limit=capital, quotes=lambda _: current_quotes)
    execution.qualify(spec, binding, {})
    pending_path = out / 'pending.json'
    _save(out / 'definition.json', d)
    resumed_count = len(rows)
    new_decisions = 0
    worker_receipts = []
    try:
        load_started = time.perf_counter()
        with closing(LoadedStrategy.from_strategy_package(release, trusted=True, persistent=persistent_worker)) as strategy:
            cold_load_seconds = time.perf_counter() - load_started
            worker_receipts.append(strategy.last_worker_receipt)
            for index in range(len(rows), len(records)):
                record, now = records[index], times[index]
                quotes = record['quotes']
                if set(quotes) != set(spec.symbols):
                    raise ValueError('every USD-M valuation requires a complete quote cross-section')
                current_quotes = []
                for symbol, quote in quotes.items():
                    observed = _utc(quote['observed_at'])
                    if observed > now or (now - observed).total_seconds() > controller.limits.max_quote_age_seconds:
                        raise ValueError('quote is future or stale')
                    current_quotes.append(Quote(symbol, D(str(quote['price'])), observed))
                # Persist quotes through controller._atomic so book_funding's
                # store.load() never reverts mark prices to a prior bar.
                def _apply_quotes():
                    for quote in current_quotes:
                        broker.set_quote(quote)
                controller._atomic(_apply_quotes)
                pending = _load(pending_path) if pending_path.exists() else None
                if pending is not None and pending['index'] < index:
                    pending_path.unlink()
                    pending = None
                if pending is None:
                    held = {p.instrument_id: p.quantity for p in controller.account().positions}
                    funding = []
                    for settlement in record['settlements']:
                        at = _utc(settlement['event_time'])
                        symbol = settlement['symbol']
                        if at != now or symbol not in spec.symbols:
                            raise ValueError('settlement must be delivered at its causal event clock')
                        mark_price = D(str(settlement['mark_price']))
                        if mark_price <= 0:
                            raise ValueError('positive settlement mark_price required')
                        amount = -held.get(symbol, D(0)) * mark_price * D(str(settlement['rate']))
                        funding.append(dict(account_id=spec.account_id, tran_id=settlement['event_id'],
                            symbol=symbol, asset='USDT', income_type='FUNDING_FEE', amount=str(amount),
                            event_time=at.isoformat(), source='HISTORICAL_SIMULATED_SETTLEMENT',
                            event_id=settlement['event_id']))
                    pending = dict(index=index, funding=funding, receipt=None)
                    _save(pending_path, pending)
                if pending['index'] != index:
                    raise ValueError('USD-M pending decision sequence mismatch')
                for item in pending['funding']:
                    execution.book_funding(FundingEvent(**(item | dict(
                        amount=D(item['amount']), event_time=_utc(item['event_time'])))))
                if pending['receipt'] is None:
                    account = controller.account()
                    positions = {p.instrument_id: dict(quantity=str(p.quantity),
                        entry_price=str(p.entry_price), mark_price=str(p.mark_price)) for p in account.positions}
                    equity = broker.state.cash['USDT'] + sum((p.quantity * (p.mark_price-p.entry_price)
                                                              for p in account.positions), D(0))
                    event = dict(record['event'], protocol=V2, binding=binding, event_time=now,
                        account=dict(equity=str(equity), cash=str(broker.state.cash['USDT']), positions=positions),
                        allocation=dict(currency='USDT', capital=str(capital), equity=str(equity)),
                        context=dict(simulation=SIMULATION, package_id=d['package_id']))
                    for context in event['symbols'].values():
                        for observations in context['history'].values():
                            for observation in observations:
                                for clock in ('observed_at', 'effective_at'):
                                    observation[clock] = _utc(observation[clock])
                        for observation in context['observations'].values():
                            for clock in ('observed_at', 'effective_at'):
                                observation[clock] = _utc(observation[clock])
                    validate_event(event, spec)
                    decision = strategy.decide(event, checkpoint['state'])
                    new_decisions += 1
                    worker_receipts.append(strategy.last_worker_receipt)
                    if capture_full:
                        pending['event'] = json.loads(dumps(event))
                    pending['receipt'] = json.loads(dumps(dict(binding=binding, package_id=d['package_id'],
                        event_id=event['event_id'], decision=dict(protocol=V2, **asdict(decision)))))
                    _save(pending_path, pending)
                if capture_full and 'event' not in pending:
                    raise ValueError('USD-M pending receipt missing full event audit')
                receipt = pending['receipt']
                execution.execute(dict(receipt, decision=dict(receipt['decision'],
                    targets={s: D(w) for s, w in receipt['decision']['targets'].items()})))
                controller.reconcile()
                account = controller.account()
                equity = broker.state.cash['USDT'] + sum((p.quantity * (p.mark_price-p.entry_price)
                                                          for p in account.positions), D(0))
                rows.append(dict(timestamp=now.isoformat(), nav=float(equity/capital),
                    equity=str(equity), cash=str(broker.state.cash['USDT']),
                    funding=str(broker.state.funding.get('USDT', D(0))),
                    account=json.loads(dumps(asdict(account)))))
                checkpoint['state'] = pending['receipt']['decision']['state']
                receipts.append(pending['receipt'])
                journal_entry = dict(row=rows[-1], receipt=receipts[-1])
                if capture_full:
                    full_events.append(pending['event'])
                    journal_entry['event'] = pending['event']
                with journal_path.open('ab') as journal:
                    journal.write((dumps(journal_entry) + '\n').encode())
                    journal.flush()
                    os.fsync(journal.fileno())
                checkpoint['committed_count'] = len(rows)
                _save(path, checkpoint)
                pending_path.unlink()
        orders = [json.loads(dumps(asdict(order.snapshot))) for order in broker.state.orders.values()]
        from factorlab.evaluation.research import EvaluationContext, ResearchEvaluation
        daily = pd.DataFrame(rows)
        daily['date'] = pd.to_datetime(daily.timestamp, utc=True).dt.tz_localize(None).dt.normalize()
        daily = daily.groupby('date', as_index=False).last()[['date', 'nav']].rename(columns={'nav': 'strategy_nav'})
        daily['strategy_return'] = daily.strategy_nav.pct_change(fill_method=None)
        daily.loc[0, 'strategy_return'] = daily.strategy_nav.iloc[0] - 1
        daily['benchmark_return'], daily['benchmark_nav'] = 0., 1.
        fill_rows = [dict(execution_date=pd.Timestamp(event.event_time).tz_localize(None).normalize(),
            symbol=broker.state.orders[key].snapshot.intent.instrument_id,
            executed_shares=float(event.cumulative_filled_quantity),
            execution_price=float(event.fill_price), transaction_cost=float(event.cumulative_fee),
            trade_notional=float(event.cumulative_filled_quantity * event.fill_price))
            for key, event in broker.state.confirmations.items() if event.cumulative_filled_quantity]
        fills = pd.DataFrame({
            'execution_date': pd.Series([r['execution_date'] for r in fill_rows], dtype='datetime64[ns]'),
            'symbol': pd.Series([r['symbol'] for r in fill_rows], dtype='object'),
            'executed_shares': pd.Series([r['executed_shares'] for r in fill_rows], dtype='float64'),
            'execution_price': pd.Series([r['execution_price'] for r in fill_rows], dtype='float64'),
            'transaction_cost': pd.Series([r['transaction_cost'] for r in fill_rows], dtype='float64'),
            'trade_notional': pd.Series([r['trade_notional'] for r in fill_rows], dtype='float64'),
        })
        daily['transaction_cost'] = daily.date.map(fills.groupby('execution_date').transaction_cost.sum()).fillna(0.)
        daily['turnover'] = (daily.date.map(fills.groupby('execution_date').trade_notional.sum()).fillna(0.)
                             / float(capital))
        context = EvaluationContext(dataset_id=d['data']['source_id'] + ':' + d['data']['data_version'],
            universe_id=_identity(d['symbols']), label='portfolio_return', label_id='daily_usdm_total_return',
            benchmark_id=d['evaluation']['benchmark'], calendar=tuple(daily.date.dt.strftime('%Y-%m-%d')),
            holding_days=1, periods_per_year=d['evaluation'].get('periods_per_year', 365),
            risk_free_rate=d['evaluation'].get('risk_free_rate', 0.), source_kind=d['data']['source_kind'])
        evaluation = ResearchEvaluation(context).portfolio('strategy_package_replay', daily, trades=fills,
            turnover_convention='SUM_BUY_PLUS_SELL_OVER_INITIAL_CAPITAL').to_dict()
        _save(out / 'evaluation.json', evaluation)
        report = dict(schema_version=1, workload='strategy_package_replay', definition=d,
            identity=identity, input_hashes=input_hashes, package_id=d['package_id'],
            output_level=d['output_level'], sessions=len(rows),
            final_nav=rows[-1]['nav'], final_cash=str(broker.state.cash['USDT']),
            funding=str(broker.state.funding.get('USDT', D(0))), orders=len(orders),
            metrics=evaluation['metrics'],
            execution_scope=SIMULATION, evidence=['NO LIVE MONEY', 'HISTORICAL_SIMULATION',
                'NOT_PROSPECTIVE', 'FORMAL_ADMISSION_BLOCKED'])
        _save(out / 'study.json', report)
        _save(out / 'performance.json', dict(
            worker_mode='persistent_research_worker' if persistent_worker else 'one_shot_worker',
            elapsed_seconds=time.perf_counter() - started, cold_load_seconds=cold_load_seconds,
            new_worker_decisions=new_decisions, resumed_decisions=resumed_count,
            host_lifetime_peak_memory_bytes=peak_memory_bytes()))
        _save(out / 'worker_receipts.json', worker_receipts)
        if d['output_level'] in {'standard', 'full'}:
            _save(out / 'accounts.json', rows)
            _save(out / 'decisions.json', receipts)
            _save(out / 'orders.json', orders)
            _save(out / 'fills.json', [json.loads(dumps(asdict(event)))
                for event in broker.state.confirmations.values() if event.cumulative_filled_quantity])
            _save(out / 'funding.json', [json.loads(dumps(asdict(event)))
                for event in broker.state.funding_events.values()])
        if capture_full:
            _save(out / 'events.json', full_events)
        return report
    finally:
        store.close()
