from dataclasses import dataclass

import numpy as np
import pandas as pd
import pytest

from factorlab.research.strategy_stress.study import StressStudy, run_stress_study
from factorlab.research.strategy_stress.adapters import ReplayResult
from factorlab.research.strategy_stress.scenarios import Scenario, StressComponent, transform_ohlcv


@dataclass
class ExampleAdapter:
    def validate_capabilities(self, scenario):
        return scenario.validate_capabilities({'fees'})

    def replay(self, scenario, *, path_id=0):
        dates = pd.date_range('2024-01-01', periods=80)
        returns = np.sin(np.arange(80))*.005+.001
        if scenario.components:
            returns = returns-.0002*scenario.components[0].value
        daily = pd.DataFrame(dict(equity=100*np.cumprod(1+returns), net_return=returns), index=dates)
        return ReplayResult(None, daily, pd.DataFrame(columns=['fee','notional'], index=dates[:0]), 100, {})


def test_parallel_shards_preserve_financial_results_and_fixed_family(tmp_path):
    scenarios = (Scenario(seed=19, name='baseline'),
                 Scenario((StressComponent('fees', 2, 'multiplier'),), seed=19, name='cost'),
                 Scenario((StressComponent('impact', 2, 'bps'),), seed=19, name='unsupported'))
    serial = run_stress_study({'example':ExampleAdapter()},
        StressStudy(scenarios, seed=19, path_ids=(0,1), workers=1, repetitions=100),
        tmp_path/'serial', annualization={'example':252})
    parallel = run_stress_study({'example':ExampleAdapter()},
        StressStudy(scenarios, seed=19, path_ids=(0,1), workers=2, repetitions=100),
        tmp_path/'parallel', annualization={'example':252})
    for before, after in zip(serial['runs'], parallel['runs']):
        assert before['status']==after['status']
        assert before.get('metrics')==after.get('metrics')
    assert serial['primary_inference']==parallel['primary_inference']
    assert len(serial['primary_inference'])==4
    assert sum(r['status']=='INCOMPLETE_PAIR' for r in serial['primary_inference'])==2
    shard = run_stress_study({'example':ExampleAdapter()},
        StressStudy(scenarios, seed=19, path_ids=(1,), workers=1, repetitions=100),
        tmp_path/'shard', annualization={'example':252})
    assert [r.get('metrics') for r in serial['runs'] if r['path_id']==1]==[r.get('metrics') for r in shard['runs']]


def test_native_random_replay_is_process_and_shard_invariant(tmp_path):
    from factorlab.research.strategy_stress.adapters import FundingCarryReplayAdapter
    dates = pd.date_range('2024-01-01', periods=80, tz='UTC')
    prices = 100*np.exp(np.cumsum(np.sin(np.arange(80))*.004))
    frame = pd.DataFrame(dict(open=prices, high=prices*1.01, low=prices*.99,
                              close=prices, volume=10000.), index=dates)
    adapter = FundingCarryReplayAdapter({'A':frame}, pd.DataFrame({'A':.5}, index=dates[::5]),
        {}, {'A':dict(stepSize='.01', minQty='.01', minNotional='1', tickSize='.01')},
        start=dates[0], end=dates[-1], estimand='fixed_intent')
    scenarios = (Scenario(seed=19, name='baseline'),
                 Scenario((StressComponent('news_candle', .01, 'log_return', start=2,
                     stop=10, parameters={'event_key':'paired'}),), seed=19, name='news'))
    studies = []
    for name, workers, paths in [('serial',1,(0,1)), ('parallel',2,(0,1)), ('shard',1,(1,))]:
        studies.append(run_stress_study({'native':adapter},
            StressStudy(scenarios, seed=19, path_ids=paths, workers=workers, repetitions=100),
            tmp_path/name, annualization={'native':365}))
    assert [r['metrics'] for r in studies[0]['runs']] == [r['metrics'] for r in studies[1]['runs']]
    assert studies[0]['primary_inference'] == studies[1]['primary_inference']
    assert [r['metrics'] for r in studies[0]['runs'] if r['path_id']==1] == [r['metrics'] for r in studies[2]['runs']]
    assert studies[0]['runs'][1]['metrics'] != studies[0]['runs'][3]['metrics']


def test_memory_admission_rejects_declared_overcommit():
    with pytest.raises(ValueError, match='memory budget'):
        StressStudy((Scenario(name='baseline'),), seed=0, workers=4, memory_mb=1024)


def test_news_common_event_and_missing_history_preserved():
    dates = pd.date_range('2024-01-01', periods=6)
    frame = pd.DataFrame(dict(open=100., high=101., low=99., close=100., volume=10.), index=dates)
    second = frame.copy()
    second.iloc[0]=np.nan
    scenario = Scenario((StressComponent('news_candle', .1, 'log_return',
        parameters={'event_key':'same','start_time':'2024-01-03'}),), seed=17)
    transformed = transform_ohlcv({'A':frame,'B':second}, scenario, path_id=4)
    np.testing.assert_array_equal(transformed['A'].close.iloc[1:].to_numpy(), transformed['B'].close.iloc[1:].to_numpy())
    assert transformed['B'].iloc[0].isna().all()
