"""Financial and protocol boundaries for offline parameter research."""
from dataclasses import replace
import json
import math

import numpy as np
import pandas as pd
import pytest

from factorlab.evaluation.research import MetricValue
from factorlab.research.parameter_surface import (
    Candidate, SurfaceContext, SurfaceRow, account_row, evaluation_row, load_surface, metric, surface_json,
)
from factorlab.research.objectives import (
    FrozenObjective, MetricConstraint, ObjectiveTerm, objective_search_evidence, trial_panel,
)
from factorlab.research.parameter_stability import (
    ParameterAxis, StabilityRule, adjacency, cross_window_stability, diagnose_stability,
)


def context(**kwargs):
    return replace(SurfaceContext('version', 'v1', 'VALIDATION', '2024-01-01T00:00:00Z',
        '2024-01-05T00:00:00Z', 'ALL', 'net; 3bps fees + 2bps slippage', 'BTC'), **kwargs)


def row(key, x, value, **kwargs):
    return SurfaceRow(Candidate('strategy', key, {'x': x}), context(),
                      {'net_return': metric(value), 'max_drawdown': metric(.1)}, 'receipt-' + key, **kwargs)


def objective(ids=('a', 'b'), **kwargs):
    return FrozenObjective('return', tuple(Candidate('strategy', key, {'x':i+1}) for i,key in enumerate(ids)),
        context(), (ObjectiveTerm('net_return', 1, 'fraction/window'),), **kwargs)


def rule(**kwargs):
    return replace(StabilityRule('net_return', 1, .05, .05, .05, .05), **kwargs)


def test_existing_evaluation_adapter_preserves_undefined_and_checks_identity():
    from factorlab.evaluation.research import EvaluationContext, EvaluationResult
    ctx = EvaluationContext('version', 'universe', 'unused', 'unused', 'BTC',
        ('2024-01-01','2024-01-02','2024-01-03','2024-01-04'), 1, periods_per_year=365)
    evaluation = EvaluationResult('account', 'portfolio', ctx,
        {'cumulative_return':metric(.2), 'sharpe_ratio':metric(None,'no variation')}, {}, {'account':'a'})
    adapted = evaluation_row(Candidate('s','a',{'x':1}), context(), evaluation, source_receipt='a')
    assert adapted.value('net_return').value == .2
    assert adapted.value('sharpe').reason == 'no variation'
    assert adapted.value('fees').status == 'NOT_COMPUTABLE'
    with pytest.raises(ValueError, match='identities'):
        evaluation_row(Candidate('s','a',{'x':1}), context(dataset_id='other'), evaluation, source_receipt='a')


def test_account_net_metrics_initial_drawdown_cvar_and_receipts():
    ctx = context()
    returns = np.array([-.1, .1, -.02, .04])
    index = pd.date_range(ctx.start, periods=4, freq='D')
    daily = pd.DataFrame({'return': returns, 'equity': 100 * np.cumprod(1+returns)}, index=index)
    candidate = Candidate('s', 'a', {'x': 1})
    result = account_row(candidate, ctx, daily, pd.DataFrame({'notional': [10., -20.]}),
        capital=100, source_receipt='account', benchmark=pd.Series([-.02, .01, .03, .01], index=index),
        fees=.03, transaction_cost=.05)
    assert result.value('net_return').value == pytest.approx(np.prod(1+returns)-1)
    assert result.value('max_drawdown').value == pytest.approx(.1)
    assert result.value('cvar95').value == pytest.approx(.1)
    assert result.value('turnover').value == pytest.approx(.3)
    assert result.value('fills').value == 2
    assert result.value('downside_risk').value == pytest.approx(np.sqrt((.01+.0004)/4)*np.sqrt(365))
    assert result.value('beta').value == pytest.approx(np.cov(returns, [-.02, .01, .03, .01])[0,1]/np.var([-.02,.01,.03,.01], ddof=1))
    with pytest.raises(ValueError, match='calendar'):
        account_row(candidate, ctx, daily.iloc[1:], None, capital=100, source_receipt='x')


def test_terminal_total_loss_remains_a_real_financial_outcome():
    ctx = context()
    daily = pd.DataFrame({'return':[0.,0.,0.,-1.], 'equity':[100.,100.,100.,0.]},
                         index=pd.date_range(ctx.start,periods=4))
    result = account_row(Candidate('s','a',{'x':1}),ctx,daily,None,capital=100,source_receipt='loss')
    assert result.value('net_return').value == -1
    assert result.value('max_drawdown').value == 1
    assert result.value('cvar95').value == 1


def test_undefined_statistics_and_missing_fills_never_rewarded():
    ctx = context()
    daily = pd.DataFrame({'return': [0.]*4, 'equity': [100.]*4}, index=pd.date_range(ctx.start, periods=4))
    r = account_row(Candidate('s', 'a', {'x': 1}), ctx, daily, None, capital=100, source_receipt='x')
    for name in ('sharpe', 'sortino', 'beta', 'correlation', 'fills', 'fees', 'turnover'):
        assert r.value(name).value is None
        assert r.value(name).reason
    assert r.value('net_return').value == 0
    assert json.loads(surface_json([r]))['rows'][0]['metrics']['sharpe']['value'] is None
    restored, = load_surface(surface_json([r]))
    assert restored == r


@pytest.mark.parametrize('bad', [float('nan'), float('inf'), None])
def test_ok_metric_must_be_finite(bad):
    with pytest.raises(ValueError):
        replace(row('a', 1, 1), metrics={'sharpe': MetricValue(bad, 'OK')})


def test_no_mutable_candidate_or_metric_aliases():
    coords = {'x': 1}
    c = Candidate('s', 'a', coords)
    coords['x'] = 3
    assert c.coordinates['x'] == 1
    with pytest.raises(TypeError):
        c.coordinates['x'] = 4
    with pytest.raises(TypeError):
        row('a', 1, 1).metrics['net_return'] = metric(3)


def test_scalar_compatibility_tie_break_and_no_test_or_diagnostic_selection():
    rows = [row('a', 1, .2), row('b', 2, .2)]
    assert objective().select(rows)['selected_id'] == 'a'
    assert replace(objective(), candidate_declarations=tuple(reversed(objective().candidate_declarations))).select(rows)['selected_id'] == 'b'
    with pytest.raises(ValueError, match='Test'):
        replace(objective(), context=context(role='TEST'))
    with pytest.raises(ValueError, match='context'):
        objective().select([replace(r, context=context(role='TEST')) for r in rows])
    with pytest.raises(ValueError, match='diagnostic'):
        objective().select([replace(rows[0], candidate=replace(rows[0].candidate, purpose='DIAGNOSTIC')), rows[1]])
    with pytest.raises(ValueError, match='complete'):
        objective().select(rows[:1])


def test_objective_freezes_coordinates_strategy_and_full_context_not_just_ids():
    rows = [row('a',1,.1),row('b',2,.2)]
    changed = [replace(rows[0], candidate=replace(rows[0].candidate, coordinates={'x':99})),rows[1]]
    with pytest.raises(ValueError, match='parameters'):
        objective().select(changed)
    with pytest.raises(ValueError, match='context'):
        objective().select([replace(r, context=context(benchmark_id='other')) for r in rows])
    with pytest.raises(ValueError, match='parameters'):
        objective().select([replace(r,candidate=replace(r.candidate,strategy_id='other')) for r in rows])


def test_composite_units_scales_absolute_beta_and_exclusion():
    obj = replace(objective(), terms=(
        ObjectiveTerm('net_return', 1, 'fraction/window', scale=.1),
        ObjectiveTerm('max_drawdown', -1, 'positive loss fraction', scale=.2, weight=.5),
        ObjectiveTerm('beta', -1, 'ratio', absolute=True, weight=.1)),
        constraints=(MetricConstraint('max_drawdown', maximum=.2),))
    a, b = row('a', 1, .2), row('b', 2, .3)
    a = replace(a, metrics={**a.metrics, 'beta': metric(-2)})
    b = replace(b, metrics={**b.metrics, 'max_drawdown': metric(.3), 'beta': metric(0)})
    result = obj.select([a, b])
    assert result['scores']['a'] == pytest.approx(2 - .25 - .2)
    assert 'infeasible' in result['rejected']['b'][0]
    assert result['selected_id'] == 'a'
    assert replace(obj, terms=obj.terms[:-1]).identity != obj.identity
    with pytest.raises(ValueError, match='unit'):
        ObjectiveTerm('fees', -1, 'fraction')


def test_invalid_metric_and_failed_account_never_rank_even_with_better_raw_return():
    obj = replace(objective(), terms=(ObjectiveTerm('sharpe', 1, 'annualized ratio'),))
    a = row('a', 1, .2)
    b = row('b', 2, 1., status='FAILED', reason='execution failed')
    b = replace(b, metrics={**b.metrics, 'sharpe': metric(99)})
    result = obj.select([a, b])
    assert result['status'] == 'NO_VALID_CANDIDATE'
    assert set(result['rejected']) == {'a', 'b'}


def test_pareto_reuses_loss_ordering_keeps_tradeoffs_and_duplicates():
    rows = [row('a', 1, .2), row('b', 2, .3), row('c', 3, .1)]
    rows[1] = replace(rows[1], metrics={**rows[1].metrics, 'max_drawdown': metric(.2)})
    obj = replace(objective(('a','b','c')), mode='PARETO', terms=(
        ObjectiveTerm('net_return', 1, 'fraction/window', scale=.1),
        ObjectiveTerm('max_drawdown', -1, 'positive loss fraction', scale=.1)))
    result = obj.select(rows)
    assert result['pareto_front'] == ['a', 'b']
    assert result['selected_id'] == 'a'


def test_trial_ledger_counts_objective_weight_freedom_and_diagnostic_accounts():
    a, b = row('a', 1, .2), row('b', 2, None)
    d = replace(row('d', 3, .4), candidate=Candidate('strategy', 'd', {'x': 3}, 'DIAGNOSTIC'))
    family = [objective(), replace(objective(), objective_id='second', terms=(
        ObjectiveTerm('net_return', 1, 'fraction/window', weight=2),))]
    evidence = objective_search_evidence(family, [a,b,d], search_id='family', scope='all declared weights')
    assert sum(r['selectable'] for r in evidence.candidates) == 4
    assert len(evidence.candidates) == 5
    assert sum(r['status'] == 'NOT_COMPUTABLE' for r in evidence.candidates) == 2
    returns = pd.DataFrame({'a':[.1,.2], 'b':[np.nan,np.nan]})
    panel = trial_panel(evidence, returns)
    assert len(panel.columns) == 4
    assert panel.iloc[:,0].equals(panel.iloc[:,2].rename(panel.columns[0]))


def test_sparse_numeric_graph_does_not_bridge_missing_level():
    graph = adjacency([Candidate('s','a',{'x':1}), Candidate('s','c',{'x':3})],
                      [ParameterAxis('x', (1,2,3), scale=2)])
    assert graph == {'a': [], 'c': []}
    graph = adjacency([Candidate('s','a',{'x':1}), Candidate('s','c',{'x':3})],
                      [ParameterAxis('x', (1,2,3), scale=2, links=((1,3),))])
    assert graph['a'][0]['distance'] == 1


def test_category_and_conditional_branches_require_explicit_edges():
    axes = [ParameterAxis('mode', ('a','b'), kind='CATEGORICAL', links=(('a','b'),)),
            ParameterAxis('x', (1,2))]
    candidates = [Candidate('s','a',{'mode':'a','x':None}),
                  Candidate('s','b',{'mode':'b','x':1}), Candidate('s','c',{'mode':'b','x':2})]
    graph = adjacency(candidates, axes)
    assert not graph['a']
    assert graph['b'][0]['candidate_id'] == 'c'
    with pytest.raises(ValueError, match='explicit'):
        ParameterAxis('mode', ('a','b'), kind='CATEGORICAL')


def test_two_axis_graph_uses_edges_not_mixed_unit_diagonals():
    axes = [ParameterAxis('hours',(1,2),scale=1), ParameterAxis('money',(100,1000),scale=900)]
    declared = [Candidate('s',str(i),{'hours':h,'money':m})
                for i,(h,m) in enumerate([(1,100),(1,1000),(2,100),(2,1000)])]
    graph = adjacency(declared,axes)
    assert {e['candidate_id'] for e in graph['0']} == {'1','2'}
    assert all(e['distance'] == 1 for e in graph['0'])


def test_category_sensitivity_is_discrete_and_separately_thresholded():
    axes = [ParameterAxis('x',('fast','slow'),kind='CATEGORICAL',links=(('fast','slow'),))]
    rows = [row('a','fast',.1),row('b','slow',.12)]
    diagnostic = diagnose_stability(rows,axes,rule(max_sensitivity=0,max_category_contrast=.03))
    assert diagnostic['regions'] == [['a','b']]
    assert diagnostic['diagnostics']['a']['numeric_sensitivity'] is None
    assert diagnostic['diagnostics']['a']['category_contrast'] == pytest.approx(.02)
    assert not diagnose_stability(rows,axes,rule(max_category_contrast=.01))['regions']


def test_numeric_scaling_and_log_axis_are_dimensionally_invariant():
    rows = [row('a',1,.10), row('b',2,.12), row('c',3,.11)]
    first = diagnose_stability(rows, [ParameterAxis('x',(1,2,3),scale=2)], rule())
    rescaled = [replace(r, candidate=replace(r.candidate, coordinates={'x':r.candidate.coordinates['x']*1000})) for r in rows]
    second = diagnose_stability(rescaled, [ParameterAxis('x',(1000,2000,3000),scale=2000)], rule())
    assert first['diagnostics'] == second['diagnostics']
    assert first['regions'] == [['a','b','c']]
    assert first['peak_id'] == 'b'
    assert first['representative_id'] == 'c'
    axis = ParameterAxis('x',(1,10,100),scale=math.log(10),transform='LOG')
    graph = adjacency([Candidate('s',str(x),{'x':x}) for x in axis.levels], [axis])
    assert graph['1'][0]['distance'] == pytest.approx(1)


def test_failed_neighbors_coverage_and_isolated_points_are_not_stable():
    rows = [row('a',1,.1), row('b',2,None), row('c',3,.1)]
    result = diagnose_stability(rows,[ParameterAxis('x',(1,2,3))],rule())
    assert not result['regions']
    assert result['diagnostics']['a']['coverage'] == 0
    assert result['diagnostics']['a']['local_decay'] is None
    isolated = diagnose_stability([row('a',1,.1)],[ParameterAxis('x',(1,2,3))],rule())
    assert isolated['representative_id'] is None


def test_study_protocol_rejects_unexecuted_coordinates_and_overlapping_test():
    from factorlab.experiments.parameter_robustness_study import validate_protocol
    from factorlab.research.regime_optimization import ResearchFold
    from .regime_synthetic import study_configuration
    source = study_configuration()
    spec = dict(
        candidates=dict(
            grid=[dict(id=str(v), entry_factor=v) for v in (.5, .75, 1.)],
            signal=[dict(id='dual_ma_24_168', horizon_multiplier=1),
                    dict(id='dual_ma_72_504', horizon_multiplier=3)]),
        diagnostic_candidates=[], validation_sources=['f1', 'f2'],
        selection_window='f2',
        test=['2024-07-01T00:00:00Z', '2024-09-01T00:00:00Z'])
    folds = [ResearchFold(f['id'],*f['train'],*f['validation'],*f['test']) for f in source['folds']]
    validate_protocol(spec,source,folds)
    with pytest.raises(ValueError,match='follow'):
        validate_protocol({**spec,'test':['2024-05-01T00:00:00Z','2024-09-01T00:00:00Z']},source,folds)
    altered = json.loads(json.dumps(spec))
    altered['candidates']['grid'][0]['entry_factor'] = .25
    with pytest.raises(ValueError,match='exact source'):
        validate_protocol(altered,source,folds)
    with pytest.raises(ValueError,match='no extra diagnostics'):
        validate_protocol({**spec,'diagnostic_candidates':['extra']},source,folds)


def test_study_cli_requires_caller_owned_specification(capsys):
    from factorlab.experiments.parameter_robustness_study import main

    with pytest.raises(SystemExit) as error:
        main(['--data', 'data', '--validation-source', 'validation', '--output', 'output'])
    assert error.value.code == 2
    assert '--specification' in capsys.readouterr().err


def test_diagnostic_surface_never_supplies_formal_representative():
    rows = [row('a',1,.1),row('b',2,.11)]
    diagnostic = [replace(r, candidate=replace(r.candidate,purpose='DIAGNOSTIC')) for r in rows]
    result = diagnose_stability(diagnostic,[ParameterAxis('x',(1,2))],rule())
    assert result['regions'] == [['a','b']]
    assert result['representative_id'] is None
    with pytest.raises(ValueError, match='separately'):
        diagnose_stability([rows[0],diagnostic[1]],[ParameterAxis('x',(1,2))],rule())


def test_cross_window_requires_same_estimand_and_preserves_absence():
    rows = [row('a',1,.1), row('b',2,.11)]
    a = diagnose_stability(rows,[ParameterAxis('x',(1,2))],rule())
    rows2 = [replace(r, context=context(window_id='v2',start='2024-02-01T00:00:00Z',end='2024-02-05T00:00:00Z')) for r in rows]
    rows2[1] = replace(rows2[1],metrics={'net_return':metric(.8)})
    b = diagnose_stability(rows2,[ParameterAxis('x',(1,2))],rule())
    result = cross_window_stability([a,b])
    assert result['stable_frequency'] == {'a':.5,'b':.5}
    assert result['region_jaccard'] == 0
    with pytest.raises(ValueError, match='same strategy'):
        cross_window_stability([a,{**b,'coordinates':{'a':{'x':2}}}])
