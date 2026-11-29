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


def test_noncausal_input_is_rejected_before_private_code(monkeypatch):
    runtime, event = fixture()
    event['symbols']['NEW']['history']['closed_bar'][0]['effective_at'] = '2025-01-06T21:00:00Z'
    with pytest.raises(ValueError, match='noncausal'):
        runtime.decide(event, {})


def test_packages_with_same_private_module_names_use_fresh_workers(tmp_path):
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
    for amount in (1, 3):
        (source / 'entry.py').write_text(code.replace('AMOUNT', str(amount)), encoding='utf-8')
        archive = tmp_path / f'release-{amount}.zip'
        build_signal_package(private_source=source, source_files=['entry.py'], signal_module='entry',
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


def test_reference_asset_cannot_generate_order(monkeypatch):
    runtime, event = fixture()
    def signal(*args):
        return dict(target_weights={'READ': 0.2}, orders=[dict(ticker='READ', amount=1, direction='BUY')],
                    state=args[8], market_state={}, signal_time=args[9].isoformat(), execution_time=args[10].isoformat())
    monkeypatch.setattr(runtime, '_signal', lambda: signal)
    with pytest.raises(ValueError, match='trading pool'):
        runtime.decide(event, {})
