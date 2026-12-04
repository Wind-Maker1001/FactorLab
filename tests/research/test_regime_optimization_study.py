"""Orchestration tests without accessing the historical payoff panel."""
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from factorlab.experiments.regime_optimization_study import paired_inference, select_fold
from factorlab.market.regime import fit_regime_classifier
from factorlab.research.regime_optimization import ResearchFold


SPEC = Path(__file__).parents[2] / 'configs/research/p19_06_regime_optimization.json'


def test_selection_freezes_separate_maps_and_persists_search(tmp_path):
    spec = json.loads(SPEC.read_text())
    index = pd.date_range('2023-01-01', '2024-03-01', freq='h', tz='UTC')
    x = np.arange(len(index))
    close = pd.Series(100*np.exp(.00001*x + .01*np.sin(.01*x)), index=index)
    classifier = fit_regime_classifier(close.iloc[:8760])
    bounds = spec['folds'][0]
    fold = ResearchFold('f1', *bounds['train'], *bounds['validation'], *bounds['test'])
    daily = pd.DataFrame({'return': np.sin(np.arange(60))*.001},
                         index=pd.date_range('2024-01-01', periods=60, tz='UTC'))
    calls = []
    def run(kind, schedule, start, end):
        calls.append((kind, start, end))
        return SimpleNamespace(daily=daily.copy(), fills=pd.DataFrame(),
                               events=pd.DataFrame(), metrics={'average_exposure': .5}, audit=None)
    engine = SimpleNamespace(close=close.to_frame('BTCUSDT'), run=run, output_level='summary')
    policy, scale = select_fold(engine, 'signal', fold, classifier, spec, tmp_path, 'protocol')
    assert policy.fixed_candidate == spec['signal_candidates'][0]
    assert policy.trend_mapping == (policy.fixed_candidate,)*3
    assert policy.high_risk_multiplier == .5
    assert scale == 1.
    assert all(start == fold.validation_start and end == fold.validation_end
               for _, start, end in calls)
    for name, count in [('fixed', 2), ('trend', 8), ('risk', 3)]:
        selection = json.loads((tmp_path / name / 'selection.json').read_text())
        assert len(selection['search']['candidates']) == count
        assert (tmp_path / name / 'overfitting.json').exists()


def test_paired_inference_holm_family_and_negative_direction():
    spec = json.loads(SPEC.read_text())
    spec['inference']['bootstrap_repetitions'] = 100
    spec['inference']['confidence_level'] = .9
    index = pd.date_range('2024-03-01', periods=100, tz='UTC')
    rng = np.random.default_rng(1906)
    returns = rng.normal(0, .001, len(index))
    accounts = {}
    for kind in ('grid', 'signal'):
        accounts[kind] = {arm: SimpleNamespace(daily=pd.DataFrame(
            {'return': returns + (-.001 if arm == 'D' else 0)}, index=index))
            for arm in spec['arms']}
    rows = paired_inference(accounts, spec)
    primary = [r for r in rows if r['primary']]
    assert len(primary) == 2
    assert all(r['one_sided_p'] > .99 and not r['reject'] for r in primary)
    assert len(rows) == 12
    assert all(r['stationary']['method'] == 'stationary_bootstrap' for r in rows)
    assert all(r['stationary']['confidence_level'] == .9 for r in rows)
    assert all(r['paired_risk_intervals']['max_drawdown']['bootstrap_status'] == 'OK'
               for r in rows)
