from dataclasses import asdict
from decimal import Decimal as D
import json

import pytest

from factorlab.research.strategy_package_funding import SIMULATION, run_funding_replay
from factorlab.strategies.package import build_package, install_package
from factorlab.strategies.protocol import StrategySpecV2, V2


def fixture(tmp_path):
    spec = StrategySpecV2('external-signed', '1', 'BINANCE_USDM', 'research', ['NEWUSDT'],
        'target_weights', dict(data_types=['quote'], history_limit=1, historical_observations=False),
        dict(kind='interval', interval_seconds=60), dict(version='1', migration='reset', from_versions=[]),
        dict(currency='USDT', requested=D(1000)), dict(order_types=['MARKET'], time_in_force=['GTC'],
        shorting=True, fractional_quantities=True, reduce_only=True))
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'strategy.py').write_text('''from decimal import Decimal
from factorlab.strategies.protocol import StrategySpecV2, DecisionV2
class Strategy:
    def describe(self):
        return StrategySpecV2(**SPEC)
    def decide(self, event, state):
        n = state.get('n', 0)
        weight = [Decimal('.4'), Decimal('-.3'), Decimal(0)][n]
        return DecisionV2('target_weights', targets={'NEWUSDT': weight}, state={'n': n+1})
SPEC = ''' + repr(asdict(spec)))
    requirements = {k: asdict(spec)[k] for k in ('data', 'schedule', 'state', 'capital', 'execution')}
    requirements['capital']['requested'] = '1000'
    archive = tmp_path / 'package.zip'
    manifest = build_package(source, dict(schema_version=2, interface=V2,
        strategy_id=spec.strategy_id, strategy_version='1', market=spec.market,
        account_id=spec.account_id, symbols=spec.symbols, execution_mode='target_weights',
        requirements=requirements, code_commit='a'*40, entrypoint='strategy:Strategy',
        files={'strategy.py': ''}, configuration={}, dependencies=[], evidence={'synthetic': True},
        migration='wait_flat', runtime_profile='lightweight'), archive)
    release, _ = install_package(archive, tmp_path / 'releases')
    records = []
    for n, price in enumerate(('100', '110', '105')):
        now = f'2026-11-16T12:0{n}:00+00:00'
        observation = dict(observed_at=now, effective_at=now, source='fixture', payload={'price': price})
        event = dict(event_id=f'quote:{n}', event_time=now, data_type='quote', historical=False,
            symbols={'NEWUSDT': dict(watermark=now, observations={'quote': observation},
                                     history={'quote': [observation]})})
        records.append(dict(event=event, quotes={'NEWUSDT': dict(price=price, observed_at=now)},
            settlements=[] if n == 0 else [dict(symbol='NEWUSDT', event_id=f'funding:{n}',
                event_time=now, rate='.001', mark_price=price)]))
    inputs = {'events': tmp_path / 'events.json'}
    inputs['events'].write_text(json.dumps(records))
    definition = dict(schema_version=1, package_id=manifest['package_id'], market='binance_usdm',
        symbols=spec.symbols, account=dict(currency='USDT', initial_cash=1000),
        execution=dict(simulation=SIMULATION, steps={'NEWUSDT': '.001'}, fee_rate='.001'),
        data=dict(source_kind='SYNTHETIC', source_id='fixture', data_version='1'),
        evaluation=dict(benchmark='cash'), output_level='full')
    return release, definition, inputs


def test_native_signed_account_funding_fees_and_resume(tmp_path):
    release, definition, inputs = fixture(tmp_path)
    out = tmp_path / 'out'
    result = run_funding_replay(release, definition, inputs, out)
    accounts = json.loads((out / 'accounts.json').read_text())
    orders = json.loads((out / 'orders.json').read_text())
    events = json.loads((out / 'events.json').read_text())
    evaluation = json.loads((out / 'evaluation.json').read_text())
    assert len(orders) == 4  # long, close long, open short, close short
    # Sum all four fills, including both legs of the long-to-short crossing.
    gross = sum(D(order['cumulative_filled_quantity']) * price
                for order, price in zip(orders, map(D, ('100', '110', '110', '105')), strict=True))
    assert evaluation['metrics']['portfolio_turnover']['value'] == pytest.approx(float(gross / D(1000)))
    assert evaluation['metadata']['metric_conventions']['portfolio_turnover'] == 'SUM_BUY_PLUS_SELL_OVER_INITIAL_CAPITAL'
    # On funding-settlement bar 1 (quote=110), book_funding must NOT revert mark_price to bar 0 (100).
    assert events[1]['account']['positions']['NEWUSDT']['mark_price'] == '110'
    assert evaluation['context']['periods_per_year'] == 365
    assert accounts[0]['account']['positions'][0]['quantity'] == '3.996'
    assert D(accounts[1]['account']['positions'][0]['quantity']) < 0
    assert accounts[-1]['account']['positions'] == []
    assert D(result['funding']) != 0
    assert D(result['final_cash']) > 1000
    assert result['final_nav'] == pytest.approx(float(D(result['final_cash']) / 1000))
    assert run_funding_replay(release, definition, inputs, out) == result
    # An independent account starts from collateral, never from the previous state.
    other = run_funding_replay(release, definition, inputs, tmp_path / 'other')
    assert other == result
    from factorlab.experiments.strategy_package_workloads import run_strategy_package
    monkey_inputs = dict(inputs, definition=tmp_path / 'definition.json')
    monkey_inputs['definition'].write_text(json.dumps(definition))
    import os
    from unittest.mock import patch
    with patch.dict(os.environ, FACTORLAB_RESEARCH_STRATEGY_ROOT=str(release.parent)):
        submitted = run_strategy_package(monkey_inputs, tmp_path / 'submitted')
    assert submitted['final_nav'] == result['final_nav']


def test_recovery_after_execution_before_checkpoint(tmp_path, monkeypatch):
    from factorlab.research import strategy_package_funding as module
    release, definition, inputs = fixture(tmp_path)
    original = module._save
    def interrupt(path, value):
        if path.name == 'checkpoint.json' and value['committed_count'] > 0:
            raise RuntimeError('interrupted after account commit')
        original(path, value)
    monkeypatch.setattr(module, '_save', interrupt)
    with pytest.raises(RuntimeError, match='interrupted'):
        run_funding_replay(release, definition, inputs, tmp_path / 'out')
    monkeypatch.setattr(module, '_save', original)
    recovered = run_funding_replay(release, definition, inputs, tmp_path / 'out')
    cold = run_funding_replay(release, definition, inputs, tmp_path / 'cold')
    assert recovered == cold


def test_recovery_after_committed_step_reconciles_and_matches_cold(tmp_path, monkeypatch):
    from factorlab.research import strategy_package_funding as module
    release, definition, inputs = fixture(tmp_path)
    original = module._save
    def interrupt_second(path, value):
        # Allow index 0 to commit completely (committed_count == 1), then crash at index 1.
        if path.name == 'pending.json' and value.get('index') == 1 and value.get('receipt') is not None:
            raise RuntimeError('interrupted at second decision after first committed')
        original(path, value)
    monkeypatch.setattr(module, '_save', interrupt_second)
    with pytest.raises(RuntimeError, match='interrupted at second'):
        run_funding_replay(release, definition, inputs, tmp_path / 'mid')
    checkpoint = json.loads((tmp_path / 'mid' / 'checkpoint.json').read_text())
    assert checkpoint['committed_count'] == 1
    monkeypatch.setattr(module, '_save', original)
    recovered = run_funding_replay(release, definition, inputs, tmp_path / 'mid')
    cold = run_funding_replay(release, definition, inputs, tmp_path / 'cold')
    assert recovered == cold


def test_output_level_summary_retains_identical_financials(tmp_path):
    release, definition, inputs = fixture(tmp_path)
    full_out = tmp_path / 'full'
    summary_out = tmp_path / 'summary'
    full_res = run_funding_replay(release, definition, inputs, full_out)
    summary_def = dict(definition, output_level='summary')
    summary_res = run_funding_replay(release, summary_def, inputs, summary_out)
    for key in ('final_nav', 'final_cash', 'funding', 'orders', 'metrics'):
        assert summary_res[key] == full_res[key]
    assert (full_out / 'accounts.json').is_file()
    assert (full_out / 'orders.json').is_file()
    assert not (summary_out / 'accounts.json').exists()
    assert not (summary_out / 'orders.json').exists()
    assert (summary_out / 'study.json').is_file()
    assert (summary_out / 'evaluation.json').is_file()
    # summary/standard must not incur full-event storage inside decision_receipts.jsonl.
    summary_journal = [json.loads(line) for line in (summary_out / 'decision_receipts.jsonl').read_text().splitlines()]
    assert all('event' not in row for row in summary_journal)


def _zero_fill_fixture(tmp_path, *, mode='hold'):
    spec = StrategySpecV2('external-hold', '1', 'BINANCE_USDM', 'research', ['NEWUSDT'],
        'target_weights', dict(data_types=['quote'], history_limit=1, historical_observations=False),
        dict(kind='interval', interval_seconds=60), dict(version='1', migration='reset', from_versions=[]),
        dict(currency='USDT', requested=D(1000)), dict(order_types=['MARKET'], time_in_force=['GTC'],
        shorting=True, fractional_quantities=True, reduce_only=True))
    source = tmp_path / 'source'
    source.mkdir()
    body = (
        "return DecisionV2('target_weights', targets={}, state={'n': n+1})"
        if mode == 'hold' else
        "return DecisionV2('target_weights', targets={'NEWUSDT': Decimal('0.00001')}, state={'n': n+1})"
    )
    (source / 'strategy.py').write_text('''from decimal import Decimal
from factorlab.strategies.protocol import StrategySpecV2, DecisionV2
class Strategy:
    def describe(self):
        return StrategySpecV2(**SPEC)
    def decide(self, event, state):
        n = state.get('n', 0)
        ''' + body + '''
SPEC = ''' + repr(asdict(spec)), encoding='utf-8')
    requirements = {k: asdict(spec)[k] for k in ('data', 'schedule', 'state', 'capital', 'execution')}
    requirements['capital']['requested'] = '1000'
    archive = tmp_path / 'package.zip'
    manifest = build_package(source, dict(schema_version=2, interface=V2,
        strategy_id=spec.strategy_id, strategy_version='1', market=spec.market,
        account_id=spec.account_id, symbols=spec.symbols, execution_mode='target_weights',
        requirements=requirements, code_commit='a'*40, entrypoint='strategy:Strategy',
        files={'strategy.py': ''}, configuration={}, dependencies=[], evidence={'synthetic': True},
        migration='wait_flat', runtime_profile='lightweight'), archive)
    release, _ = install_package(archive, tmp_path / 'releases')
    records = []
    for n, price in enumerate(('100', '110', '105')):
        now = f'2026-11-16T12:0{n}:00+00:00'
        observation = dict(observed_at=now, effective_at=now, source='fixture', payload={'price': price})
        event = dict(event_id=f'quote:{n}', event_time=now, data_type='quote', historical=False,
            symbols={'NEWUSDT': dict(watermark=now, observations={'quote': observation},
                                     history={'quote': [observation]})})
        records.append(dict(event=event, quotes={'NEWUSDT': dict(price=price, observed_at=now)},
            settlements=[] if n == 0 else [dict(symbol='NEWUSDT', event_id=f'funding:{n}',
                event_time=now, rate='.001', mark_price=price)]))
    inputs = {'events': tmp_path / 'events.json'}
    inputs['events'].write_text(json.dumps(records), encoding='utf-8')
    definition = dict(schema_version=1, package_id=manifest['package_id'], market='binance_usdm',
        symbols=spec.symbols, account=dict(currency='USDT', initial_cash=1000),
        execution=dict(simulation=SIMULATION, steps={'NEWUSDT': '1'}, fee_rate='.001'),
        data=dict(source_kind='SYNTHETIC', source_id='fixture', data_version='1'),
        evaluation=dict(benchmark='cash'), output_level='full')
    return release, definition, inputs


@pytest.mark.parametrize('mode', ['hold', 'below_step'])
def test_zero_fill_usdm_replay_evaluates_cleanly(tmp_path, mode):
    release, definition, inputs = _zero_fill_fixture(tmp_path, mode=mode)
    out = tmp_path / 'out'
    result = run_funding_replay(release, definition, inputs, out)
    assert result['orders'] == 0
    assert result['final_nav'] == pytest.approx(1.0)
    assert D(result['final_cash']) == D('1000')
    assert D(result['funding']) == D('0')
    assert result['metrics']['number_of_trades']['status'] == 'OK'
    assert result['metrics']['number_of_trades']['value'] == 0.0
    assert result['metrics']['total_transaction_cost']['status'] == 'OK'
    assert result['metrics']['total_transaction_cost']['value'] == 0.0
    assert result['metrics']['portfolio_turnover']['status'] == 'OK'
    assert result['metrics']['portfolio_turnover']['value'] == 0.0
    assert json.loads((out / 'fills.json').read_text()) == []
    assert len(json.loads((out / 'events.json').read_text())) == 3


def _assert_full_audit_equal(actual_dir, expected_dir):
    for filename in ('events.json', 'decisions.json', 'accounts.json',
                     'orders.json', 'fills.json', 'funding.json',
                     'study.json', 'evaluation.json'):
        assert json.loads((actual_dir / filename).read_text()) == json.loads((expected_dir / filename).read_text()), filename


def test_full_event_audit_recovery_fault_injection_suite(tmp_path, monkeypatch):
    from factorlab.research import strategy_package_funding as module
    from factorlab.strategies.loader import LoadedStrategy

    release, definition, inputs = fixture(tmp_path)
    cold_dir = tmp_path / 'cold'
    cold = run_funding_replay(release, definition, inputs, cold_dir)
    assert len(json.loads((cold_dir / 'events.json').read_text())) == 3
    original_save = module._save

    # 1. Interrupt after multiple committed decisions (committed_count == 2), resume without re-invoking committed decisions.
    d1 = tmp_path / 'fault_multi_committed'
    def fail_at_index_2(path, value):
        if path.name == 'pending.json' and value.get('index') == 2 and value.get('receipt') is None:
            raise RuntimeError('crash before decision 2')
        original_save(path, value)
    monkeypatch.setattr(module, '_save', fail_at_index_2)
    with pytest.raises(RuntimeError, match='crash before decision 2'):
        run_funding_replay(release, definition, inputs, d1)
    assert json.loads((d1 / 'checkpoint.json').read_text())['committed_count'] == 2
    monkeypatch.setattr(module, '_save', original_save)
    calls_1 = []
    orig_decide = LoadedStrategy.decide
    def spy_decide(self, event, state):
        calls_1.append(event['event_id'])
        return orig_decide(self, event, state)
    monkeypatch.setattr(LoadedStrategy, 'decide', spy_decide)
    assert run_funding_replay(release, definition, inputs, d1) == cold
    assert calls_1 == ['quote:2']
    _assert_full_audit_equal(d1, cold_dir)
    monkeypatch.setattr(LoadedStrategy, 'decide', orig_decide)

    # 2. Interrupt AFTER saving pending receipt & event, BEFORE account execution/commit.
    d2 = tmp_path / 'fault_after_pending_receipt'
    orig_execute = module.PaperStrategyExecution.execute
    crashed_2 = [False]
    def crash_before_exec(self, receipt):
        if receipt['event_id'] == 'quote:1' and not crashed_2[0]:
            crashed_2[0] = True
            raise RuntimeError('crash after pending receipt saved')
        return orig_execute(self, receipt)
    monkeypatch.setattr(module.PaperStrategyExecution, 'execute', crash_before_exec)
    with pytest.raises(RuntimeError, match='crash after pending receipt saved'):
        run_funding_replay(release, definition, inputs, d2)
    monkeypatch.setattr(module.PaperStrategyExecution, 'execute', orig_execute)
    calls_2 = []
    def spy_decide_2(self, event, state):
        calls_2.append(event['event_id'])
        return orig_decide(self, event, state)
    monkeypatch.setattr(LoadedStrategy, 'decide', spy_decide_2)
    assert run_funding_replay(release, definition, inputs, d2) == cold
    # Neither quote:0 (committed) nor quote:1 (pending receipt saved) may re-invoke strategy.decide.
    assert calls_2 == ['quote:2']
    _assert_full_audit_equal(d2, cold_dir)
    monkeypatch.setattr(LoadedStrategy, 'decide', orig_decide)

    # 3. Interrupt AFTER all decisions committed (committed_count == 3) BEFORE events.json is written.
    d3 = tmp_path / 'fault_before_events_write'
    def fail_events_write(path, value):
        if path.name == 'events.json':
            raise RuntimeError('crash before events.json')
        original_save(path, value)
    monkeypatch.setattr(module, '_save', fail_events_write)
    with pytest.raises(RuntimeError, match='crash before events.json'):
        run_funding_replay(release, definition, inputs, d3)
    assert json.loads((d3 / 'checkpoint.json').read_text())['committed_count'] == 3
    assert not (d3 / 'events.json').exists()
    monkeypatch.setattr(module, '_save', original_save)
    monkeypatch.setattr(LoadedStrategy, 'decide', lambda *a, **kw: pytest.fail('committed decision re-invoked'))
    assert run_funding_replay(release, definition, inputs, d3) == cold
    _assert_full_audit_equal(d3, cold_dir)
    monkeypatch.setattr(LoadedStrategy, 'decide', orig_decide)

    # 4. Torn / uncommitted tail appended to decision_receipts.jsonl after committed prefix.
    d4 = tmp_path / 'fault_uncommitted_tail'
    monkeypatch.setattr(module, '_save', fail_at_index_2)
    with pytest.raises(RuntimeError, match='crash before decision 2'):
        run_funding_replay(release, definition, inputs, d4)
    monkeypatch.setattr(module, '_save', original_save)
    with (d4 / 'decision_receipts.jsonl').open('ab') as fh:
        fh.write(b'{"row": {}, "receipt": {}, "event": {"bogus": true}}\n{"partial":')
    assert run_funding_replay(release, definition, inputs, d4) == cold
    _assert_full_audit_equal(d4, cold_dir)

    # 5. Repeated interruptions across multiple steps and finalization.
    d5 = tmp_path / 'fault_repeated'
    def fail_ckpt_1(path, value):
        if path.name == 'checkpoint.json' and value.get('committed_count') == 1:
            raise RuntimeError('crash at ckpt 1')
        original_save(path, value)
    monkeypatch.setattr(module, '_save', fail_ckpt_1)
    with pytest.raises(RuntimeError, match='crash at ckpt 1'):
        run_funding_replay(release, definition, inputs, d5)
    monkeypatch.setattr(module, '_save', fail_at_index_2)
    with pytest.raises(RuntimeError, match='crash before decision 2'):
        run_funding_replay(release, definition, inputs, d5)
    monkeypatch.setattr(module, '_save', fail_events_write)
    with pytest.raises(RuntimeError, match='crash before events.json'):
        run_funding_replay(release, definition, inputs, d5)
    monkeypatch.setattr(module, '_save', original_save)
    assert run_funding_replay(release, definition, inputs, d5) == cold
    _assert_full_audit_equal(d5, cold_dir)
