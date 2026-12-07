from copy import deepcopy
from dataclasses import asdict
from decimal import Decimal as D
import json
from pathlib import Path

import pandas as pd
import pytest

from factorlab.strategies.components import (
    allocate_weights, combine_scores, eligible_symbols, factor_scores,
    rank_scores, rebalance_due, risk_overlay,
)
from factorlab.factors.momentum import MomentumFactor
from factorlab.strategies.loader import LoadedStrategy, StrategyPackageError
from factorlab.research.strategy_component_study import prepare_study, run_study, search_evidence
from factorlab.strategies.package import digest
from examples.strategy_package_research.composed import ComposedMomentum
from examples.strategy_package_research.prepare import prepare


def test_components_intersection_direction_and_explicit_exits():
    scores = combine_scores([{'B': 2., 'A': 2., 'C': 3.}, {'B': 4., 'A': 4.}], [.5, .5])
    assert scores == {'B': 3., 'A': 3.}
    universe = eligible_symbols(['B', 'A', 'C'], {'A': True, 'B': True, 'C': False})
    assert rank_scores(scores, universe, count=1) == ['B']
    assert rank_scores({'B': -2., 'A': 1.}, universe, count=1, direction=-1) == ['B']
    assert allocate_weights(['A', 'B'], [], gross=D('.8')) == {'A': 0, 'B': 0}
    assert allocate_weights(['A', 'B'], ['B'], gross=D('.8')) == {'A': 0, 'B': D('.8')}
    assert risk_overlay({'A': D('.8'), 'B': D('.8')}, gross_cap='.6', per_name_cap='.5') == {
        'A': D('.30'), 'B': D('.30')}
    assert allocate_weights(['A', 'B'], ['A', 'B'], method='score', scores={'A': -1, 'B': 3}) == {
        'A': D('.25'), 'B': D('.75')}


def test_hard_risk_precedes_cadence_and_band():
    kwargs = dict(every=100, current={'A': D('.9')}, desired={'A': D('.4')}, band=D('1'))
    assert not rebalance_due(2, 1, **kwargs)
    assert rebalance_due(2, 1, hard_risk=True, **kwargs)
    assert rebalance_due(100, 1, every=5, current={'A': D('.8')}, desired={'A': D('.6')})


def test_existing_factor_bounded_prefix_and_missing_history():
    def event(closes):
        return {'symbols': {'A': {'history': {'closed_bar': [
            {'effective_at': date.isoformat(), 'payload': {'close': close}}
            for date, close in zip(pd.date_range('2024-01-01', periods=len(closes)), closes)]}}}}
    assert factor_scores(event([10, 11]), ['A'], MomentumFactor(2)) == {}
    earlier = event([10, 11, 12])
    scores = factor_scores(earlier, ['A'], MomentumFactor(2))
    assert scores['A'] == pytest.approx(.2)
    future = event([10, 11, 12, 1000])
    bounded = deepcopy(future)
    bounded['symbols']['A']['history']['closed_bar'] = bounded['symbols']['A']['history']['closed_bar'][:3]
    assert factor_scores(bounded, ['A'], MomentumFactor(2)) == scores


def test_composed_json_state_and_hard_risk():
    strategy = ComposedMomentum(['A'], lookback=2, second_window=3, count=1,
                                trend_filter=False, rebalance_every=100, band='1')
    bars = [{'effective_at': date.isoformat(), 'payload': {'close': close}}
            for date, close in zip(pd.date_range('2024-01-01', periods=4), [10, 11, 12, 13])]
    event = dict(historical=True, symbols={'A': {'history': {'closed_bar': bars}}},
                 account={'equity': 1000, 'positions': {'A': {'quantity': 70}}},
                 allocation={'gross_cap': .8})
    warm = strategy.decide(event, {})
    assert warm.targets == {} and warm.state['session'] == 0
    event['historical'] = False
    decision = strategy.decide(event, {'session': 1, 'last_rebalance': 1})
    assert decision.targets == {'A': D('.4')}
    assert json.loads(json.dumps(decision.state))['last_rebalance'] == 2


def test_dynamic_cap_and_scaled_hard_risk_share_effective_limit():
    strategy = ComposedMomentum(['A'], lookback=2, second_window=3, count=1,
                                trend_filter=False, gross='.8', per_name_cap='1',
                                risk_scale='.5', rebalance_every=100, band='1')
    bars = [{'effective_at': date.isoformat(), 'payload': {'close': close}}
            for date, close in zip(pd.date_range('2024-01-01', periods=4), [10, 11, 12, 13])]
    event = dict(historical=False, symbols={'A': {'history': {'closed_bar': bars}}},
                 account={'equity': 1000, 'positions': {'A': {'quantity': 30}}},
                 allocation={'gross_cap': '.4'})
    decision = strategy.decide(event, {'session': 1, 'last_rebalance': 1})
    assert decision.targets == {'A': D('.2')}
    event['account']['positions']['A']['quantity'] = D(200) / D(13)
    assert strategy.decide(event, decision.state).targets == {}


def test_decimal_rounding_never_exceeds_gross_cap():
    symbols = [str(i) for i in range(11)]
    allocated = allocate_weights(symbols, symbols)
    assert sum(allocated.values(), D(0)) <= D(1)
    capped = risk_overlay({str(i): D('.1') for i in range(18)}, gross_cap='1')
    assert sum(capped.values(), D(0)) <= D(1)
    assert all(D(0) <= value <= D('.1') for value in capped.values())


def study_fixture(tmp_path):
    base = tmp_path / 'base'
    prepare(base, commit='a' * 40)
    inputs = {name: base / (name + '.json') for name in (
        'definition', 'bars', 'calendar', 'securities', 'fees', 'actions', 'benchmark', 'reference_observations')}
    def factory(configuration):
        strategy = ComposedMomentum(**configuration)
        spec = asdict(strategy.describe())
        requirements = {key: spec[key] for key in ('data', 'schedule', 'state', 'capital', 'execution')}
        requirements['capital']['requested'] = str(requirements['capital']['requested'])
        return dict(schema_version=2, interface='FACTORLAB_DECISION_V2', strategy_id=spec['strategy_id'],
                    strategy_version=spec['version'], market=spec['market'], account_id=spec['account_id'],
                    symbols=spec['symbols'], execution_mode=spec['decision_kind'], requirements=requirements,
                    code_commit='a' * 40, entrypoint='composed:ComposedMomentum', configuration=configuration,
                    evidence={'source_kind': 'SYNTHETIC'}, migration='wait_flat', dependencies=[],
                    files={'composed.py': ''})
    config = dict(symbols=['IBM', 'ORCL'], lookback=3, second_window=5, count=1, trend_filter=False,
                  calendar_id='SYNTHETIC_SESSIONS_V1')
    return inputs, factory, config


def test_complete_candidate_ledger_and_package_identity(tmp_path):
    inputs, factory, config = study_fixture(tmp_path)
    candidates = [dict(candidate_id=name, configuration=dict(config, lookback=window),
                       coordinates={'lookback': window}, selectable=True)
                  for name, window in [('short', 3), ('long', 6), ('invalid', 0)]]
    source = Path(__file__).resolve().parents[2] / 'examples/strategy_package_research'
    plan = prepare_study(source, factory, candidates, inputs, tmp_path / 'study', commit='a' * 40)
    assert len(plan['candidates']) == 3
    assert plan['candidates'][2]['status'] == 'NOT_COMPUTABLE'
    assert plan['candidates'][0]['package_id'] != plan['candidates'][1]['package_id']
    assert 'package_id' not in plan['candidates'][2]
    evidence = search_evidence(plan, search_id='family', scope='all declared attempts',
        return_definition='net daily', cost_definition='dated fees', window_id='window',
        source_receipts={'plan': 'receipt'})
    assert len(evidence.candidates) == 3 and evidence.candidates[2]['status'] == 'NOT_COMPUTABLE'


def test_component_runtime_mismatch_rejected_before_strategy_code(tmp_path):
    inputs, factory, config = study_fixture(tmp_path)
    source = Path(__file__).resolve().parents[2] / 'examples/strategy_package_research'
    plan = prepare_study(source, factory, [dict(candidate_id='one', configuration=config,
        coordinates={}, selectable=True)], inputs, tmp_path / 'study', commit='a' * 40)
    release = tmp_path / 'study/releases' / plan['candidates'][0]['package_id']
    manifest = json.loads((release / 'manifest.json').read_text())
    manifest['evidence']['component_runtime_sha256'] = '0' * 64
    manifest['package_id'] = digest({key: value for key, value in manifest.items() if key != 'package_id'})
    (release / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(StrategyPackageError, match='component runtime'):
        LoadedStrategy.from_strategy_package(release, trusted=True)


def test_dispatch_preserves_pre_task_failure_reason(monkeypatch):
    import factorlab.experiments.research_dispatch as dispatch_module
    from factorlab.research.strategy_component_study import _dispatch_candidate

    monkeypatch.setattr(dispatch_module, 'dispatch', lambda *_: {
        'state': 'FAILED', 'local': {'state': 'FAILED', 'error': 'explicit Tracker failure'}})
    result = _dispatch_candidate(('manifest.json', 'output'))
    assert result['status'] == 'FAILED'
    assert result['reason'] == 'explicit Tracker failure'


def test_runner_continues_after_failed_candidate(tmp_path, monkeypatch):
    inputs, factory, config = study_fixture(tmp_path)
    source = Path(__file__).resolve().parents[2] / 'examples/strategy_package_research'
    root = tmp_path / 'study'
    prepare_study(source, factory, [dict(candidate_id=name, configuration=config,
        coordinates={}, selectable=True) for name in ['failed', 'good']], inputs, root, commit='a' * 40)
    monkeypatch.setenv('FACTORLAB_RESEARCH_STRATEGY_ROOT', str(root / 'releases'))
    import factorlab.research.strategy_component_study as module
    def dispatch(argument):
        if Path(argument[0]).stem == 'failed':
            return {'status': 'FAILED', 'reason': 'deliberate worker failure'}
        return {'status': 'COMPLETED', 'tracker': {'experiment_id': 'independent'}}
    monkeypatch.setattr(module, '_dispatch_candidate', dispatch)
    result = run_study(root / 'study-plan.json', tmp_path / 'result')
    assert [record['status'] for record in result['candidates']] == ['FAILED', 'COMPLETED']
    assert 'reason' not in result['candidates'][1]
    assert result['candidates'][1]['tracker']['experiment_id'] == 'independent'
