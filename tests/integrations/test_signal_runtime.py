"""Independent synthetic signals exercise conversion, not proprietary rules."""
from decimal import Decimal
from datetime import datetime

import pandas as pd
import pytest

from factorlab.strategies.signal_runtime import ResearchSignalStrategy


def fixture():
    cfg = dict(strategy_id='synthetic', version='1', branch='synthetic', state_version='1',
        input_columns=['OLD', 'READ'], trade_symbols=['OLD'],
        symbol_mapping={'OLD': 'NEW', 'READ': 'REF'}, history_limit=2,
        benchmark_series='SYNTHETIC_TOTAL_RETURN', reference_source='SYNTHETIC',
        execution=dict(order_types=['LIMIT'], time_in_force=['DAY'], shorting=True,
                       fractional_quantities=True, reduce_only=False))
    runtime = ResearchSignalStrategy('test', '20', cfg, 'unused')
    days = ['2025-01-02', '2025-01-03']
    def observation(day, **payload):
        return dict(observed_at=day+'T21:00:00Z', effective_at=day+'T21:00:00Z',
                    payload=dict(session=day, **payload))
    bars = [observation(day, adjusted_close=10, adjusted_volume=1000, adjusted_open=9) for day in days]
    envelope = dict(history={'closed_bar': bars})
    event = dict(event_time='2025-01-06T14:30:00Z', symbols={'NEW': envelope},
        references={'REF': envelope}, allocation=dict(cash='10', positions={'NEW': '2'}, margin_call=False, nav_adjustment='0'),
        context=dict(execution_session='2025-01-06', coverage_start='2025-01-02', coverage_end='2025-01-06',
            calendar=[dict(date=day, open='09:30', close='16:00') for day in [*days, '2025-01-06']],
            factors={'NEW': '0.5'}, benchmark={'SYNTHETIC_TOTAL_RETURN': dict(
                series_id='SYNTHETIC_TOTAL_RETURN', history=[observation(day, close=100) for day in days])}))
    return runtime, event


@pytest.mark.parametrize('adjustment', ['0', '-3.5'])
def test_original_order_amounts_are_not_recomputed_from_weights(monkeypatch, adjustment):
    runtime, event = fixture()
    event['allocation']['nav_adjustment'] = adjustment
    seen = {}
    def signal(version, branch, close, volume, opening, benchmark, holdings, nav, state, signal_date, execution_date):
        seen.update(holdings=holdings, nav=nav, peak=state['peak'])
        return dict(target_weights={'OLD': -0.8, 'READ': 0},
            orders=[dict(ticker='OLD', amount=1.25, direction='SELL')], state=dict(state, week=[2025, 2]),
            market_state={}, signal_time=signal_date.isoformat(), execution_time=execution_date.isoformat())
    monkeypatch.setattr(runtime, '_signal', lambda: signal)
    result = runtime.decide(event, {})
    expected_nav = float(Decimal(50) + Decimal(adjustment))
    assert seen == dict(holdings={'OLD': 4.0}, nav=expected_nav, peak=expected_nav)
    assert event['allocation']['cash'] == '10'
    assert result.targets == {'NEW': Decimal('-0.625')}
    assert result.state['checkpoint']['week'] == [2025, 2]
    result.validate(runtime.describe())
    assert runtime.describe().schedule['event'] == 'session_open'
    assert runtime.describe().symbols == ['NEW']
    assert set(runtime.describe().data['references']) == {'REF'}


@pytest.mark.parametrize('direction,expected', [('BUY', Decimal(1)), ('SELL', Decimal(-1))])
def test_deployment_raw_step_truncates_after_adjustment_without_changing_signal(monkeypatch, direction, expected):
    runtime, event = fixture()
    runtime.configuration['raw_quantity_step'] = '1'
    runtime.configuration['execution']['fractional_quantities'] = False

    def signal(*args):
        return dict(target_weights={'OLD': -0.8},
            orders=[dict(ticker='OLD', amount=3.75, direction=direction)], state=args[8],
            market_state={}, signal_time=args[9].isoformat(), execution_time=args[10].isoformat())

    monkeypatch.setattr(runtime, '_signal', lambda: signal)
    decision = runtime.decide(event, {})
    assert decision.targets == {'NEW': expected}
    assert decision.state['last_signal']['orders'] == [dict(ticker='OLD', amount=3.75, direction=direction)]
    assert decision.state['last_signal']['target_weights'] == {'OLD': -0.8}
    decision.validate(runtime.describe())


def test_nondecision_and_checkpoint_resume(monkeypatch):
    runtime, event = fixture()
    checkpoint = dict(week=[2025, 2], peak=65, budget=0.4)
    def signal(*args):
        assert args[8] == dict(checkpoint, margin_call=False)
        return dict(target_weights=None, orders=[], state=args[8], market_state={},
                    signal_time=args[9].isoformat(), execution_time=args[10].isoformat())
    monkeypatch.setattr(runtime, '_signal', lambda: signal)
    result = runtime.decide(event, {'checkpoint': checkpoint})
    assert result.targets == {}
    assert result.state['last_signal']['target_weights'] is None
    assert result.state['checkpoint']['peak'] == 65


@pytest.mark.parametrize('cash,position', [('20', '0'), ('10', '2'), ('10000', '2000')])
def test_capital_and_forced_margin_state_are_instance_inputs(monkeypatch, cash, position):
    runtime, event = fixture()
    event['allocation'].update(cash=cash, positions={'NEW': position}, margin_call=True)
    expected_nav = float(Decimal(cash) + Decimal(position) / Decimal('.5') * 10)
    def signal(*args):
        assert args[7] == expected_nav
        assert args[8]['peak'] == expected_nav
        assert args[8]['margin_call'] is True
        return dict(target_weights={'OLD': 0, 'READ': 0}, orders=[], state=args[8], market_state={},
                    signal_time=args[9].isoformat(), execution_time=args[10].isoformat())
    monkeypatch.setattr(runtime, '_signal', lambda: signal)
    decision = runtime.decide(event, {})
    assert decision.state['checkpoint']['peak'] == expected_nav
    assert decision.state['last_signal']['target_weights'] == {'OLD': 0, 'READ': 0}


def test_sleeve_interface_converts_weights_and_preserves_checkpoint(monkeypatch):
    runtime, event = fixture()
    runtime.configuration.update(signal_interface='sleeve_signal',
        signal_parameters={'case': 'normal'}, order_conversion={'factory_version': 208})
    seen = {}

    class Sleeve:
        def __init__(self, version, close, volume, benchmark, case):
            seen.update(version=version, case=case, columns=list(close))

        def calculate(self, signal_date, execution, quantities, nav, peak, margin_call, state):
            seen.update(quantities=quantities, nav=nav, peak=peak, margin_call=margin_call)
            return dict(target_weights={'OLD': 0}, state=dict(last_iso_week=[2025, 2]),
                market_state={}, signal_time=signal_date.date().isoformat(),
                target_execution_time=execution.date().isoformat())

    monkeypatch.setattr(runtime, '_signal', lambda: Sleeve)
    decision = runtime.decide(event, {'checkpoint': {'peak': 65}})
    assert seen == dict(version='1', case='normal', columns=['OLD', 'READ'],
                        quantities={'OLD': 4.0}, nav=50, peak=65, margin_call=False)
    assert decision.targets == {'NEW': Decimal('-.5')}
    assert decision.order_sequence == ('NEW',)
    assert decision.state['checkpoint'] == dict(last_iso_week=[2025, 2], peak=65, margin_call=False)
    decision.validate(runtime.describe())


def test_noncausal_input_is_rejected_before_private_code(monkeypatch):
    runtime, event = fixture()
    event['symbols']['NEW']['history']['closed_bar'][0]['effective_at'] = '2025-01-06T21:00:00Z'
    with pytest.raises(ValueError, match='noncausal'):
        runtime.decide(event, {})


@pytest.mark.parametrize('position,amount,direction,weight,expected', [
    ('5', '2', 'SELL', 0.5, '-20'),
    ('-5', '2', 'BUY', -0.5, '20'),
    ('0', '3', 'BUY', 0.5, '30'),
    ('5', '5', 'SELL', 0, '-50'),
    ('-5', '5', 'BUY', 0, '50'),
])
def test_split_signal_snapshot_and_execution_units(monkeypatch, position, amount, direction, weight, expected):
    import copy
    import json

    runtime, event = fixture()
    runtime.configuration['raw_quantity_step'] = '1'
    event['context'].update(execution_session='2024-07-15', coverage_start='2024-07-11',
        coverage_end='2024-07-15', calendar=[dict(date=day, open='09:30', close='16:00')
            for day in ['2024-07-11', '2024-07-12', '2024-07-15']])
    event['event_time'] = '2024-07-15T13:30:00Z'
    price = Decimal('1700.6700134277344')
    # This total-return factor deliberately differs from the explicit split ratio.
    factor = Decimal('0.125')
    event['context']['factors'] = {'NEW': str(factor)}
    for envelope in [*event['symbols'].values(), *event['references'].values()]:
        for day, row in zip(['2024-07-11', '2024-07-12'], envelope['history']['closed_bar']):
            row.update(observed_at=day+'T20:00:00Z', effective_at=day+'T20:00:00Z')
            row['payload'].update(session=day, adjusted_close=float(price * factor))
    for day, row in zip(['2024-07-11', '2024-07-12'],
                        event['context']['benchmark']['SYNTHETIC_TOTAL_RETURN']['history']):
        row.update(observed_at=day+'T20:00:00Z', effective_at=day+'T20:00:00Z')
        row['payload']['session'] = day
    signal_account = dict(cash='100000', positions={'NEW': position},
                          nav_adjustment='12.5', margin_call=False)
    event['allocation'] = dict(signal_account, positions={'NEW': str(Decimal(position) * 10)},
                               cash='99990', margin_call=True)
    event['context'].update(signal_allocation=copy.deepcopy(signal_account),
                            execution_quantity_ratios={'NEW': '10'})
    expected_nav = float(Decimal('100012.5') + Decimal(position) * price)

    def signal(*args):
        assert args[6]['OLD'] == float(Decimal(position) / factor)
        assert args[7] == pytest.approx(expected_nav)
        assert args[8]['peak'] == pytest.approx(expected_nav)
        assert args[8]['margin_call'] is False
        quantity = abs(args[6]['OLD']) if weight == 0 else float(Decimal(amount) / factor)
        return dict(target_weights={'OLD': weight},
            orders=[dict(ticker='OLD', amount=quantity, direction=direction)],
            state=args[8], market_state={}, signal_time=args[9], execution_time=args[10])

    monkeypatch.setattr(runtime, '_signal', lambda: signal)
    first = runtime.decide(event, {})
    assert first.targets == {'NEW': Decimal(expected)}
    resumed = runtime.decide(event, json.loads(json.dumps(first.state)))
    assert resumed.targets == first.targets
    assert resumed.state['checkpoint'] == first.state['checkpoint']
    assert event['allocation']['positions']['NEW'] == str(Decimal(position) * 10)

    event['context']['signal_allocation']['cash'] = '90000'

    def next_signal(*args):
        assert args[7] == pytest.approx(expected_nav - 10000)
        assert args[8]['peak'] == pytest.approx(expected_nav)
        assert 1 - args[7] / args[8]['peak'] == pytest.approx(10000 / expected_nav)
        return dict(target_weights=None, orders=[], state=args[8], market_state={},
                    signal_time=args[9], execution_time=args[10])

    monkeypatch.setattr(runtime, '_signal', lambda: next_signal)
    after_loss = runtime.decide(event, json.loads(json.dumps(resumed.state)))
    assert after_loss.state['checkpoint']['peak'] == resumed.state['checkpoint']['peak']


def test_explicit_same_basis_snapshot_preserves_no_action_decision(monkeypatch):
    import copy

    runtime, event = fixture()

    def signal(*args):
        return dict(target_weights={'OLD': 0.5},
            orders=[dict(ticker='OLD', amount=1.25, direction='BUY')],
            state=args[8], market_state={}, signal_time=args[9], execution_time=args[10])

    monkeypatch.setattr(runtime, '_signal', lambda: signal)
    baseline = runtime.decide(event, {})
    event['context'].update(signal_allocation=copy.deepcopy(event['allocation']),
                            execution_quantity_ratios={})
    explicit = runtime.decide(event, {})
    assert explicit.targets == baseline.targets
    assert explicit.state == baseline.state


@pytest.mark.parametrize('layout', ['top_level', 'nested_regular', 'nested_namespace'])
def test_packages_with_same_private_module_names_use_fresh_workers(tmp_path, layout):
    from factorlab.strategies.loader import LoadedStrategy
    from factorlab.strategies.package import install_package
    from factorlab.strategies.signal_package import build_signal_package

    runtime, event = fixture()
    source = tmp_path / 'private'
    source.mkdir()
    code = '''calls = 0

def calculate_signal(version, branch, close, volume, opening, benchmark, holdings, nav, state, signal_date, execution_date):
    global calls
    calls += 1
    assert calls == 1
    return dict(target_weights={'OLD': 0}, orders=[dict(ticker='OLD', amount=AMOUNT, direction='SELL')],
                state=dict(state, calls=calls), market_state={},
                signal_time=signal_date.isoformat(), execution_time=execution_date.isoformat())
'''
    event.update(protocol='FACTORLAB_DECISION_V2', event_id='synthetic-session', data_type='closed_bar',
        binding=dict(market='ALPACA_US_EQUITY', account_id='test', instance_id='instance',
                     allocation_id='allocation', strategy_id='synthetic'), account={})
    event['event_time'] = datetime.fromisoformat(event['event_time'])
    for envelope in [*event['symbols'].values(), *event['references'].values()]:
        envelope['watermark'] = 'synthetic'
        for row in envelope['history']['closed_bar']:
            row['observed_at'] = datetime.fromisoformat(str(row['observed_at']))
            row['effective_at'] = datetime.fromisoformat(str(row['effective_at']))
            row['source'] = 'SYNTHETIC'
            row['payload'].update(price_basis='yahoo_ratio', interval_seconds=86400)
        envelope['observations'] = {'closed_bar': envelope['history']['closed_bar'][-1]}
    module = 'entry' if layout == 'top_level' else 'nested.entry'
    entry = source / (module.replace('.', '/') + '.py')
    entry.parent.mkdir(parents=True, exist_ok=True)
    for amount in (1, 3):
        (source / 'root_helper.py').write_text(f'AMOUNT = {amount}\n', encoding='utf-8')
        entry.write_text('from root_helper import AMOUNT\n' + code, encoding='utf-8')
        (source / '__init__.py').write_text('import root_helper\n', encoding='utf-8')
        sources = ['__init__.py', 'root_helper.py', entry.relative_to(source).as_posix()]
        if layout != 'top_level':
            (entry.parent / 'helper.py').write_text(f'AMOUNT = {amount}\n', encoding='utf-8')
            entry.write_text('import root_helper\nfrom helper import AMOUNT\n' + code, encoding='utf-8')
            sources.append('nested/helper.py')
        if layout == 'nested_regular':
            (entry.parent / '__init__.py').write_text('import root_helper\n', encoding='utf-8')
            sources.append('nested/__init__.py')
        archive = tmp_path / f'release-{amount}.zip'
        build_signal_package(private_source=source, source_files=sources, signal_module=module,
            configuration=runtime.configuration, account_id='test', capital='20', code_commit='a'*40,
            destination=archive, evidence={'synthetic': True})
        release, _ = install_package(archive, tmp_path / 'installed')
        loaded = LoadedStrategy.from_strategy_package(release, trusted=True)
        try:
            first = loaded.decide(event, {})
            resumed = loaded.decide(dict(event, event_id='restart'), first.state)
            assert first.targets == resumed.targets == {'NEW': Decimal(str(-amount/2))}
            assert resumed.state['checkpoint']['calls'] == 1
        finally:
            loaded.close()


@pytest.mark.parametrize('position', ['1', '2', '-1', '-2'])
def test_full_close_restores_exact_raw_position(monkeypatch, position):
    runtime, event = fixture()
    runtime.configuration['raw_quantity_step'] = '1'
    runtime.configuration['execution']['fractional_quantities'] = False
    event['context']['factors']['NEW'] = '0.23'
    event['allocation']['positions']['NEW'] = position

    def signal(*args):
        return dict(target_weights={'OLD': 0},
            orders=[dict(ticker='OLD', amount=abs(args[6]['OLD']),
                         direction='SELL' if args[6]['OLD'] > 0 else 'BUY')],
            state=args[8], market_state={}, signal_time=args[9], execution_time=args[10])

    monkeypatch.setattr(runtime, '_signal', lambda: signal)
    assert runtime.decide(event, {}).targets == {'NEW': -Decimal(position)}


@pytest.mark.parametrize('timestamps', [False, True])
@pytest.mark.parametrize('no_orders', [False, True])
def test_signal_dates_are_canonical_json_across_checkpoint_resume(monkeypatch, timestamps, no_orders):
    from factorlab.trading.storage import dumps, decode
    from factorlab.strategies.protocol import decision_payload
    import json

    runtime, event = fixture()

    def signal(*args):
        date = (lambda value: value) if timestamps else (lambda value: str(value.date()))
        return dict(target_weights=None if no_orders else {'OLD': 0},
            orders=[] if no_orders else [dict(ticker='OLD', amount=1, direction='SELL')],
            state=args[8], market_state={}, signal_time=date(args[9]), execution_time=date(args[10]))

    monkeypatch.setattr(runtime, '_signal', lambda: signal)
    first = runtime.decide(event, {})
    first.validate(runtime.describe())
    resumed_state = decode(json.loads(dumps(decision_payload(first))))['state']
    resumed = runtime.decide(event, resumed_state)
    for decision in (first, resumed):
        assert decision.state['last_signal']['signal_time'] == '2025-01-03T00:00:00'
        assert decision.state['last_signal']['execution_time'] == '2025-01-06T00:00:00'


def test_admitted_reference_and_trade_history_fit_worker_request_budget():
    from factorlab.strategies.protocol import MAX_REQUEST_BYTES
    from factorlab.strategies.protocol import spec_payload
    from factorlab.trading.storage import dumps

    runtime, event = fixture()
    cfg = runtime.configuration
    cfg['input_columns'] = ['OLD', *[f'READ{i}' for i in range(8)]]
    cfg['symbol_mapping'] = {'OLD': 'NEW', **{f'READ{i}': f'REF{i}' for i in range(8)}}
    cfg['history_limit'] = 1000
    declaration = runtime.describe()
    row = dict(observed_at='2025-01-03T21:00:00+00:00', effective_at='2025-01-03T21:00:00+00:00',
        source='SYNTHETIC', payload=dict(session='2025-01-03', price_basis='yahoo_ratio',
        interval_seconds=86400, open='123.456789012345', high='124.456789012345',
        low='122.456789012345', close='123.456789012345', volume='12345678',
        adjusted_open='123.456789012345', adjusted_close='123.456789012345',
        adjusted_volume='12345678', adjustment_factor='1.000000000000'))
    envelope = dict(history={'closed_bar': [row] * 1000}, observations={'closed_bar': row})
    event['symbols'] = {'NEW': envelope}
    event['references'] = {f'REF{i}': envelope for i in range(8)}
    request = dict(operation='decide', manifest=spec_payload(declaration), event=event, state={})
    assert 4 * 1024 * 1024 < len(dumps(request).encode('utf-8')) <= MAX_REQUEST_BYTES
    cfg['history_limit'] = 252
    cfg['input_columns'] = ['OLD', *[f'READ{i}' for i in range(38)]]
    cfg['symbol_mapping'] = {'OLD': 'NEW', **{f'READ{i}': f'REF{i}' for i in range(38)}}
    runtime.describe()
    envelope['history']['closed_bar'] = [row] * 252
    event['references'] = {f'REF{i}': envelope for i in range(38)}
    event['symbols'] = {'NEW': dict(history=envelope['history'],
        observations=dict(envelope['observations'], quote=dict(row, payload=dict(bid='123', ask='124'))))}
    benchmark = event['context']['benchmark']['SYNTHETIC_TOTAL_RETURN']
    benchmark['history'] = [benchmark['history'][0]] * 252
    request.update(manifest=dict(file='strategy.py', package=True, version='1',
        parameters=dict(configuration=cfg, account_id='test', capital='20', signal_module='entry'),
        **{'class': 'Strategy'}), state=dict(checkpoint=dict(peak=50, week=[2025, 2])))
    assert 4 * 1024 * 1024 < len(dumps(request).encode('utf-8')) <= MAX_REQUEST_BYTES


def test_signal_date_validation_is_preserved(monkeypatch):
    runtime, event = fixture()
    def signal(*args):
        return dict(target_weights=None, orders=[], state=args[8], market_state={},
                    signal_time='2025-01-02', execution_time=args[10])
    monkeypatch.setattr(runtime, '_signal', lambda: signal)
    with pytest.raises(ValueError, match='different session dates'):
        runtime.decide(event, {})


@pytest.mark.parametrize('field', ['state', 'manifest'])
def test_complete_request_budget_is_enforced_before_pool_or_spawn(monkeypatch, field):
    import factorlab.strategies.loader as loader
    from factorlab.strategies.protocol import MAX_REQUEST_BYTES

    loaded = object.__new__(loader.LoadedStrategy)
    loaded.manifest = {}
    state = {}
    if field == 'state':
        state['large'] = 'é' * MAX_REQUEST_BYTES
    else:
        loaded.manifest['large'] = 'é' * MAX_REQUEST_BYTES
    monkeypatch.setattr(loader._WORKER_POOL, 'acquire', lambda *a, **k: pytest.fail('pool acquired'))
    monkeypatch.setattr(loader.subprocess, 'Popen', lambda *a, **k: pytest.fail('worker spawned'))
    with pytest.raises(loader.StrategyWorkerError, match='request exceeds size limit'):
        loaded._call('decide', {}, state)


@pytest.mark.parametrize('factor,step', [('0.23', '1'), ('0.47', '0.1')])
def test_near_close_reductions_and_grouped_orders_do_not_snap(monkeypatch, factor, step):
    from decimal import ROUND_DOWN
    runtime, event = fixture()
    runtime.configuration['raw_quantity_step'] = step
    event['context']['factors']['NEW'] = factor

    def signal(*args):
        return dict(target_weights={'OLD': 0}, orders=[
            dict(ticker='OLD', amount=args[6]['OLD'], direction='SELL'),
            dict(ticker='OLD', amount=0.001, direction='BUY')], state=args[8],
            market_state={}, signal_time=args[9], execution_time=args[10])

    monkeypatch.setattr(runtime, '_signal', lambda: signal)
    held = Decimal(str(float(Decimal('2') / Decimal(factor))))
    raw = (-held + Decimal('.001')) * Decimal(factor)
    expected = (raw / Decimal(step)).to_integral_value(rounding=ROUND_DOWN) * Decimal(step)
    assert runtime.decide(event, {}).targets == {'NEW': expected}


def test_worker_request_limit_counts_encoded_bytes(monkeypatch, capsys, tmp_path):
    import io
    import sys
    from pathlib import Path
    from types import SimpleNamespace
    from factorlab.strategies import worker
    from factorlab.strategies.protocol import MAX_REQUEST_BYTES

    monkeypatch.setattr(sys, 'argv', ['worker.py', str(Path(worker.__file__).parents[2]), str(tmp_path)])
    monkeypatch.setattr(sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(
        ('é' * (MAX_REQUEST_BYTES // 2 + 1)).encode('utf-8'))))
    worker.main()
    assert 'strategy request exceeds size limit' in capsys.readouterr().out


def test_trade_history_and_latest_are_in_aggregate_declaration_budget():
    runtime, _ = fixture()
    runtime.configuration['history_limit'] = 1000
    runtime.configuration['input_columns'] = [f'T{i}' for i in range(10)]
    runtime.configuration['trade_symbols'] = runtime.configuration['input_columns']
    runtime.configuration['symbol_mapping'] = {s: s for s in runtime.configuration['input_columns']}
    with pytest.raises(ValueError, match='histories and latest'):
        runtime.describe()


def test_reference_asset_cannot_generate_order(monkeypatch):
    runtime, event = fixture()
    def signal(*args):
        return dict(target_weights={'READ': 0.2}, orders=[dict(ticker='READ', amount=1, direction='BUY')],
                    state=args[8], market_state={}, signal_time=args[9].isoformat(), execution_time=args[10].isoformat())
    monkeypatch.setattr(runtime, '_signal', lambda: signal)
    with pytest.raises(ValueError, match='trading pool'):
        runtime.decide(event, {})
