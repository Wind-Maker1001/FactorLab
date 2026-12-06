import json

import pandas as pd
import pytest

from factorlab.research.frozen_inputs import FrozenInputSession
from factorlab.trading.storage import dumps, decode


def inputs():
    dates = pd.bdate_range('2023-01-02', periods=5)
    bars = {'X': pd.DataFrame({'close': [1., 2., 3., 4., 5.],
        'volume': [10.] * 5, 'open': [1.] * 5}, index=dates)}
    cfg = dict(input_columns=['X'], trade_symbols=['X'], symbol_mapping={'X': 'OFFICIAL'},
        benchmark_series='INDEX')
    identity = dict(source='test', dataset_version='v1', action_version='a1',
        price_basis='yahoo_ratio', calendar='test', timezone='America/New_York',
        open='09:30', close='16:00')
    return cfg, bars, bars['X'].close, identity


def event(session, day, allocation=None):
    return session.event(execution=pd.Timestamp(day), binding={'instance_id': 'one'},
        allocation=allocation or {'positions': {}, 'cash': '100'}, factors={'OFFICIAL': 1})


def test_incremental_prefix_records_are_immutable_and_serializable():
    cfg, bars, benchmark, identity = inputs()
    session = FrozenInputSession(cfg, bars, benchmark, identity=identity)
    first = event(session, '2023-01-04')
    second = event(session, '2023-01-06')
    a = first['symbols']['OFFICIAL']['history']['closed_bar']
    b = second['symbols']['OFFICIAL']['history']['closed_bar']
    assert len(a) == 2 and len(b) == 4 and a[0] is b[0]
    assert session.stats['market_records_constructed'] == 4
    assert session.stats['close_time_conversions'] == 4
    with pytest.raises(TypeError):
        a[0]['payload']['adjusted_close'] = 999
    with pytest.raises(TypeError):
        a[0].update(source='bad')
    a.clear()
    assert len(event(session, '2023-01-04')['symbols']['OFFICIAL']['history']['closed_bar']) == 2
    assert session.stats['market_records_constructed'] == 4
    assert decode(json.loads(dumps(second))) == second
    assert json.loads(json.dumps(second, default=str))['symbols']['OFFICIAL']['history']['closed_bar'][0]['payload']['adjusted_close'] == 1
    assert session.retained_bytes > 0


def test_owned_revision_future_perturbation_and_account_isolation():
    cfg, bars, benchmark, identity = inputs()
    session = FrozenInputSession(cfg, bars, benchmark, identity=identity)
    expected = event(session, '2023-01-04')
    bars['X'].loc['2023-01-02', 'close'] = 999
    assert event(session, '2023-01-04') == expected
    identity['dataset_version'] = 'v2'
    revised = FrozenInputSession(cfg, bars, benchmark, identity=identity)
    assert event(revised, '2023-01-04') != expected
    bars['X'].loc['2023-01-02', 'close'] = 1
    bars['X'].loc['2023-01-06', 'close'] = 888
    future = FrozenInputSession(cfg, bars, benchmark, identity=identity)
    assert event(future, '2023-01-04') == expected
    allocation = {'positions': {'OFFICIAL': '2'}, 'cash': '80'}
    current = event(session, '2023-01-04', allocation)
    current['allocation']['positions']['OFFICIAL'] = '99'
    assert allocation['positions']['OFFICIAL'] == '2'
    assert event(session, '2023-01-04', allocation)['allocation']['positions']['OFFICIAL'] == '2'
    assert session.identity['dataset_version'] == 'v1'


def test_security_order_mapping_and_action_revisions_are_session_owned():
    cfg, bars, benchmark, identity = inputs()
    cfg['input_columns'] = ['X', 'Y']
    cfg['trade_symbols'] = ['X', 'Y']
    cfg['symbol_mapping']['Y'] = 'SECOND'
    bars['Y'] = bars['X'] * 2
    first = FrozenInputSession(cfg, bars, benchmark, identity=identity)
    identity['action_version'] = 'revised-actions'
    cfg['input_columns'].reverse()
    cfg['symbol_mapping']['Y'] = 'REVISED'
    second = FrozenInputSession(cfg, bars, benchmark, identity=identity)
    assert list(event(first, '2023-01-04')['symbols']) == ['OFFICIAL', 'SECOND']
    assert list(event(second, '2023-01-04')['symbols']) == ['REVISED', 'OFFICIAL']
    assert first.identity['action_version'] == 'a1'
    assert second.identity['action_version'] == 'revised-actions'


def test_dst_close_uses_local_session_time():
    cfg, bars, benchmark, identity = inputs()
    dates = pd.bdate_range('2023-03-10', periods=5)
    bars['X'].index = dates
    benchmark = bars['X'].close
    session = FrozenInputSession(cfg, bars, benchmark, identity=identity)
    rows = event(session, '2023-03-14')['symbols']['OFFICIAL']['history']['closed_bar']
    assert rows[0]['effective_at'].isoformat() == '2023-03-10T21:00:00+00:00'
    assert rows[1]['effective_at'].isoformat() == '2023-03-13T20:00:00+00:00'


def test_time_semantics_and_history_limit():
    cfg, bars, benchmark, identity = inputs()
    bars['X'].loc['2023-01-03', 'volume'] = float('nan')
    session = FrozenInputSession(cfg, bars, benchmark, identity=identity)
    result = session.event(execution='2023-01-04', binding={}, allocation={}, factors={}, history_limit=1)
    row, = result['symbols']['OFFICIAL']['history']['closed_bar']
    assert row['payload']['adjusted_volume'] is None
    assert row['effective_at'].isoformat() == '2023-01-03T21:00:00+00:00'
    assert result['event_time'].isoformat() == '2023-01-04T14:30:00+00:00'
    assert result['context']['coverage_start'] == '2023-01-03'
    with pytest.raises(ValueError, match='warmup'):
        event(session, '2023-01-02')
