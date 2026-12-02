from copy import deepcopy
import json

import pandas as pd

from factorlab.strategies.portfolio_configuration import portfolio_configurations
from factorlab.strategies.portfolio_signal_runtime import PortfolioSignalStrategy
from test_signal_runtime import fixture


def test_downtime_replays_private_sessions_and_catches_up_only_latest_net_target(monkeypatch):
    cfg = dict(input_columns=['TQQQ'], trade_symbols=['TQQQ'], symbol_mapping={'TQQQ': 'TQQQ'},
               order_conversion={'factory_version': 208})
    sleeves = {'long': dict(version='long', signal_parameters={}, order_conversion={'factory_version': 208})}
    cfg['portfolio'] = portfolio_configurations(sleeves=sleeves, symbols=['TQQQ'])['expanded_equal']
    runtime = PortfolioSignalStrategy('test', 300000, cfg, 'unused')

    class Weekly:
        def __init__(self, *args, **kwargs):
            pass

        def calculate(self, t, day, quantities, nav, peak, margin_call, state):
            week = list(day.isocalendar()[:2])
            return dict(target_weights={'TQQQ': .2} if state.get('week') != week else None,
                        state={'week': week}, signal_time=t.isoformat(), target_execution_time=day.isoformat())

    monkeypatch.setattr(runtime, '_signal', lambda: Weekly)
    days = pd.to_datetime(['2025-01-02', '2025-01-03', '2025-01-06', '2025-01-07', '2025-01-08'])
    close = pd.DataFrame({'TQQQ': [100.] * len(days)}, index=days)
    volume = close * 10000
    benchmark = close.TQQQ
    initial = dict(peak=300000., margin_call=False)
    first = runtime.calculate_signal(close.loc[:days[0]], volume.loc[:days[0]], close.loc[:days[0]],
                                     benchmark.loc[:days[0]], {'TQQQ': 0.}, 300000., initial, days[0], days[1])
    restart = runtime.calculate_signal(close.loc[:days[3]], volume.loc[:days[3]], close.loc[:days[3]],
                                       benchmark.loc[:days[3]], {'TQQQ': 0.}, 300000., first['state'], days[3], days[4])
    assert restart['target_weights'] == {'TQQQ': .2}
    assert restart['market_state']['missed_rebalance_catchup']
    assert len(restart['orders']) == 1
    assert [s['date'] for s in restart['market_state']['shadow_sessions']] == ['2025-01-03', '2025-01-06', '2025-01-07']
    assert restart['state']['portfolio']['latest_target_execution'] == '2025-01-06'
    assert len(restart['state']['portfolio']['budget']['history']) == 3



class Sleeve:
    def __init__(self, version, close, volume, benchmark, **parameters):
        self.sign = 1 if version == 'long' else -1

    def calculate(self, signal_date, execution, quantities, nav, peak, margin_call, state):
        return dict(target_weights={'OLD': .2 * self.sign} if not state else None,
                    state={'calls': state.get('calls', 0) + 1}, market_state={},
                    signal_time=signal_date.isoformat(), target_execution_time=execution.isoformat())


def test_v2_bridge_uses_shadow_economies_and_shared_raw_conversion(monkeypatch):
    old, event = fixture()
    cfg = deepcopy(old.configuration)
    sleeves = {s: dict(version=s, signal_parameters={'case': 'normal'},
                        order_conversion={'factory_version': 208}) for s in ('long', 'short')}
    variants = portfolio_configurations(sleeves=sleeves, symbols=['OLD'],
                                       account_policy={'leveraged_symbol': 'OLD'},
                                       target_limits={'leveraged_symbol': 'OLD'})
    cfg.update(portfolio=variants['expanded_equal'], order_conversion={'factory_version': 208})
    runtime = PortfolioSignalStrategy('test', '20', cfg, 'unused')
    monkeypatch.setattr(runtime, '_signal', lambda: Sleeve)
    first = runtime.decide(event, {})
    assert first.targets['NEW'] == -.5
    assert first.state['checkpoint']['portfolio']['sleeves']['long']['account']['nav'] == 300000
    next_event = deepcopy(event)
    next_event['event_time'] = '2025-01-07T14:30:00Z'
    next_event['context'].update(execution_session='2025-01-07', coverage_end='2025-01-07')
    next_event['context']['calendar'].append(dict(date='2025-01-07', open='09:30', close='16:00'))
    for envelope in [*next_event['symbols'].values(), *next_event['references'].values()]:
        envelope['history']['closed_bar'].append(dict(
            observed_at='2025-01-06T21:00:00Z', effective_at='2025-01-06T21:00:00Z',
            payload=dict(session='2025-01-06', adjusted_close=10, adjusted_open=9, adjusted_volume=1000)))
    next_event['context']['benchmark']['SYNTHETIC_TOTAL_RETURN']['history'].append(dict(
        observed_at='2025-01-06T21:00:00Z', effective_at='2025-01-06T21:00:00Z',
        payload=dict(session='2025-01-06', close=100)))
    saved = json.loads(json.dumps(first.state))
    second = runtime.decide(next_event, saved)
    children = second.state['checkpoint']['portfolio']['sleeves']
    assert children['long']['account']['quantities']['OLD'] == 1
    assert children['short']['account']['quantities']['OLD'] == -1
    assert children['long']['account']['nav'] != children['short']['account']['nav']
    assert second.targets == {}
    assert len(second.state['checkpoint']['portfolio']['budget']['history']) == 1
    assert saved == json.loads(json.dumps(first.state))
    assert second.order_sequence == ()
