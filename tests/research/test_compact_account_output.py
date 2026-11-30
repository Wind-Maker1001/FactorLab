import numpy as np
import pandas as pd
import pytest

from factorlab.research.cross_sectional_economics import economic_summary, save_replay
from factorlab.research.multi_mechanism_execution import replay
from factorlab.trading.paper import PaperBroker


def scenario(rate=.001, *, days=4):
    index = pd.date_range('2024-01-01', periods=24*days, freq='h', tz='UTC')
    bars = {s: pd.DataFrame(dict(open=100., high=100., low=100., close=100., volume=10000.), index=index)
            for s in ('A', 'B')}
    rules = {s: dict(stepSize='.01', minQty='.01', minNotional='1', tickSize='.01') for s in bars}
    weights = pd.DataFrame(dict(A=[.4, -.4, .000001], B=[-.4, .4, 0.]), index=index[[0, 25, 49]])
    funding = {'A': pd.DataFrame(dict(timestamp=[index[28]], rate=[rate], mark=[100.]))}
    return index, bars, rules, weights, funding


@pytest.mark.parametrize('rate', [.001, .3, 1., 3.])
@pytest.mark.parametrize('level', ['summary', 'standard', 'full'])
def test_output_levels_preserve_execution_and_finance(monkeypatch, rate, level):
    index, bars, rules, weights, funding = scenario(rate)
    submitted, events = [], []
    submit = PaperBroker.submit_order
    apply = PaperBroker.apply

    def track_submit(self, intent):
        submitted.append(intent)
        return submit(self, intent)

    def track_apply(self, event):
        events.append(event)
        return apply(self, event)

    monkeypatch.setattr(PaperBroker, 'submit_order', track_submit)
    monkeypatch.setattr(PaperBroker, 'apply', track_apply)
    args = bars, weights, funding, rules, index[0], index[-1]
    kwargs = dict(allow_short=True, reserve_policy=dict(trigger=.1, restore=.2), fill_ratio=.003)
    baseline = replay(*args, **kwargs)
    expected_orders, expected_events = submitted[:], events[:]
    submitted.clear()
    events.clear()
    actual = replay(*args, output_level=level, **kwargs)
    assert submitted == expected_orders
    assert events == expected_events
    for key in ('terminal', 'metrics', 'attribution', 'residuals', 'capacity_usdt', 'max_participation', 'symbol_fees'):
        assert actual[key] == baseline[key]
    np.testing.assert_equal(economic_summary(actual), economic_summary(baseline))
    assert actual['summary']['trades'] == len(baseline['fills'])
    assert actual['summary']['audit_events'] == len(baseline['audit'])
    assert actual['summary']['rejected_orders'] == sum(isinstance(event, dict) for event in baseline['audit'])
    assert actual['summary']['slippage'] == sum(baseline['fills'].slippage_usdt)
    if level == 'summary':
        assert not {'daily', 'fills', 'audit', 'snapshots', 'execution_constraints'} & actual.keys()
    else:
        assert actual['orders'] == expected_orders
        pd.testing.assert_frame_equal(actual['daily'], baseline['daily'], check_exact=True)
        pd.testing.assert_frame_equal(actual['fills'], baseline['fills'], check_exact=True)
    if level == 'full':
        assert actual['audit'] == baseline['audit']
        assert actual['snapshots'] == baseline['snapshots']
    else:
        assert not actual.get('audit')


@pytest.mark.parametrize('level', ['summary', 'standard', 'full'])
def test_collateral_admission_refusal_is_counted(level):
    index, bars, rules, _, _ = scenario()
    bars['A'].loc[index[2]:, ['open', 'high', 'low', 'close']] = 300.
    weights = pd.DataFrame(dict(A=[-.4, 0.], B=[.4, 0.]), index=index[:2])
    result = replay(bars, weights, {}, rules, index[0], index[-1], allow_short=True,
        fee_rate=0, slippage_bps=0, participation=1, output_level=level)
    assert result['terminal']['termination'] == 'default_with_liability'
    assert result['summary']['rejected_orders'] == 1
    assert result['summary']['trades'] == 2


def test_compact_risk_and_observer_equivalence():
    index, bars, rules, weights, funding = scenario()
    args = bars, weights, funding, rules, index[0], index[-1]
    observed = []
    full = replay(*args, allow_short=True, output_level='full', observer=observed.append)
    expected = observed[:]
    observed.clear()
    compact = replay(*args, allow_short=True, output_level='summary', observer=observed.append)
    assert observed == expected
    np.testing.assert_equal(compact['summary'], full['summary'])
    assert compact['summary']['risk']['cvar_95'] == full['summary']['risk']['cvar_95']


def test_compact_output_cannot_be_saved_as_full_evidence(tmp_path):
    index, bars, rules, weights, funding = scenario()
    result = replay(bars, weights, funding, rules, index[0], index[-1], allow_short=True, output_level='summary')
    with pytest.raises(ValueError, match='requires full output'):
        save_replay(tmp_path/'capture', result)
    assert not (tmp_path/'capture').exists()


@pytest.mark.parametrize('kwargs', [dict(output_level='tiny'), dict(output_level='summary', capture_details=False)])
def test_invalid_output_selection_fails_before_execution(kwargs):
    index, bars, rules, weights, funding = scenario()
    with pytest.raises(ValueError, match='output_level'):
        replay(bars, weights, funding, rules, index[0], index[-1], **kwargs)
