"""Exact differential references for the distinct historical and crypto conventions."""
import math
import json

import numpy as np
import pandas as pd
import pytest

from factorlab.metrics.risk import (
    compound_nav, downside_rms, nav_drawdowns, sample_beta, sortino_ratio,
)
from factorlab.metrics.risk import performance
from factorlab.research.external_validation.replay import compute_risk_metrics
from factorlab.research.supplement_metrics import execution_metrics, return_metrics
from factorlab.research.automatic import write_json as _write


def historical_reference(returns, benchmark):
    r, m = np.asarray(returns, dtype=np.float64), np.asarray(benchmark, dtype=np.float64)
    nav = np.r_[1.0, np.cumprod(1.0 + r)]
    dd = float(np.min(nav / np.maximum.accumulate(nav) - 1.0))
    result = dict(net_return=float(nav[-1] - 1.0), max_dd=dd,
                  cagr=None, sortino=None, calmar=None, sharpe=None, beta=None, alpha=None,
                  benchmark_return=float(np.prod(1.0 + m) - 1.0) if len(m) else 0.0)
    if len(r) < 30:
        return result
    cagr = float(nav[-1] ** (252.0 / len(r)) - 1.0)
    down = float(np.sqrt(np.mean(np.minimum(r, 0.0) ** 2)))
    sd, m_var = float(r.std(ddof=1)), float(m.var(ddof=1))
    beta = float(np.cov(r, m, ddof=1)[0, 1] / m_var) if m_var > 0 else float('nan')
    result.update(cagr=cagr,
        sortino=float(np.sqrt(252.0) * r.mean() / down) if down > 0 else None,
        calmar=float(cagr / abs(dd)) if dd < 0 else None,
        sharpe=float(np.sqrt(252.0) * r.mean() / sd) if sd > 0 else None,
        beta=beta if np.isfinite(beta) else None,
        alpha=float((r.mean() - beta * m.mean()) * 252.0) if np.isfinite(beta) else None)
    return result


def crypto_reference(returns, market=None):
    r = np.asarray(returns, dtype=float)
    if not np.isfinite(r).all():
        return dict(status='NONINVESTABLE_OR_MISSING', days=len(r))
    nav = np.r_[1., np.cumprod(1+r)]
    drawdown = nav/np.maximum.accumulate(nav)-1
    std = r.std(ddof=1) if len(r) > 1 else np.nan
    downside = np.sqrt(np.mean(np.minimum(r, 0.)**2))
    annual = nav[-1]**(365/len(r))-1 if nav[-1] > 0 else -1.
    losses = np.sort(-r)[::-1]
    mass = (1 - .95) * len(r)
    whole = int(np.floor(mass))
    fraction = mass - whole
    tail_sum = losses[:whole].sum()
    if fraction:
        tail_sum += fraction * losses[whole]
    var = -float(np.quantile(-r, .95))
    result = dict(status='OK', days=len(r), net_return=float(nav[-1]-1),
        annual_return=float(annual), max_drawdown=float(-drawdown.min()),
        sharpe=float(r.mean()/std*np.sqrt(365)) if std else None,
        sortino=float(r.mean()/downside*np.sqrt(365)) if downside else None,
        calmar=float(annual/-drawdown.min()) if drawdown.min() else None,
        var_95=var, cvar_95=-float(tail_sum / mass))
    if market is not None:
        m = np.asarray(market, dtype=float)
        joint = np.isfinite(m)
        result['market_beta'] = (float(np.cov(r[joint], m[joint], ddof=1)[0, 1]
            / np.var(m[joint], ddof=1))
            if joint.sum() > 1 and np.var(m[joint]) else None)
    return result


def supplement_reference(returns):
    r = np.asarray(returns, dtype=float)
    nav = np.r_[1., np.cumprod(1 + r)]
    drawdown = 1 - nav / np.maximum.accumulate(nav)
    annual_mean = float(r.mean() * 365)
    vol = float(r.std(ddof=1) * math.sqrt(365)) if len(r) > 1 else 0.
    downside = float(np.sqrt(np.mean(np.minimum(r, 0.) ** 2)) * math.sqrt(365))
    cagr = float(nav[-1] ** (365 / len(r)) - 1)
    maximum = float(drawdown.max())
    result = dict(days=len(r), net_return=float(nav[-1] - 1), annual_mean_net_return=annual_mean,
        cagr=cagr, annual_volatility=vol, sharpe=annual_mean / vol if vol else None,
        sortino=annual_mean / downside if downside else None,
        max_drawdown=maximum, calmar=cagr / maximum if maximum else None)
    for level in (.95, .99):
        losses = np.sort(-r)[::-1]
        mass = len(r) * (1 - level)
        whole = int(math.floor(mass))
        tail = (losses[:whole].sum() + (mass - whole) * losses[whole]) / mass
        result[f'var{int(level*100)}'] = float(np.quantile(-r, level))
        result[f'cvar{int(level*100)}'] = float(tail)
        result[f'tail_observations{int(level*100)}'] = float(mass)
    return result


def assert_exact(actual, expected):
    assert list(actual) == list(expected)
    for key, value in expected.items():
        observed = actual[key]
        if isinstance(value, float):
            assert isinstance(observed, float), key
            if np.isnan(value):
                assert np.isnan(observed), key
            else:
                assert observed.hex() == value.hex(), key
        else:
            assert observed == value, key


def samples():
    rng = np.random.default_rng(1503)
    return [np.zeros(40), np.full(40, .01), np.full(40, -.01),
            np.array([-.2, .25]), np.array([-.1]), np.array([0.]),
            np.r_[-1., np.zeros(39)], np.r_[-1.1, np.zeros(39)],
            np.r_[np.nan, np.zeros(39)], np.r_[np.inf, np.zeros(39)],
            np.r_[-np.inf, np.zeros(39)],
            np.tile([.01, np.nextafter(.01, np.inf)], 20),
            rng.normal(.0003, .02, 100)[::2],
            *[rng.normal(.0003, .02, n) for n in (29, 30, 31, 365, 2049)]]


@pytest.mark.parametrize('r', samples())
@pytest.mark.parametrize('benchmark_kind', ['variable', 'constant', 'missing'])
def test_historical_exact_reference(r, benchmark_kind):
    m = np.linspace(-.02, .03, len(r)) if benchmark_kind == 'variable' else np.zeros(len(r))
    if benchmark_kind == 'missing':
        m[0] = np.nan
    with np.errstate(all='ignore'):
        assert_exact(compute_risk_metrics(r, m), historical_reference(r, m))
        assert_exact(compute_risk_metrics(pd.Series(r), pd.Series(m)), historical_reference(r, m))


@pytest.mark.parametrize('r', samples())
@pytest.mark.parametrize('market_kind', ['none', 'variable', 'zero', 'partial', 'one', 'missing'])
def test_crypto_exact_reference(r, market_kind):
    m = None if market_kind == 'none' else np.linspace(-.01, .02, len(r))
    if market_kind == 'zero':
        m[:] = 0.
    elif market_kind == 'partial':
        m[::3] = np.nan
    elif market_kind == 'one':
        m[1:] = np.nan
    elif market_kind == 'missing':
        m[:] = np.nan
    with np.errstate(all='ignore'):
        assert_exact(performance(r, m), crypto_reference(r, m))


@pytest.mark.parametrize('r', samples())
def test_supplement_exact_reference(r):
    with np.errstate(all='ignore'):
        assert_exact(return_metrics(r), supplement_reference(r))


def test_empty_and_origin_contracts():
    assert_exact(compute_risk_metrics([], []), historical_reference([], []))
    np.testing.assert_array_equal(compound_nav(np.array([])), [1.])
    r = np.array([-.2, .25])
    np.testing.assert_array_equal(nav_drawdowns(compound_nav(r)), [0., -.19999999999999996, 0.])
    with pytest.raises(ZeroDivisionError):
        performance([])
    with pytest.raises(ZeroDivisionError):
        return_metrics([])


def test_primitives_keep_observation_and_pairing_policy_in_callers():
    r = np.array([.02, -.03, 0., .04, -.05])
    assert downside_rms(r).hex() == np.sqrt(np.mean(np.minimum(r, 0.) ** 2)).hex()
    m = np.array([.01, -.02, .03, .02, -.01])
    variance = float(m.var(ddof=1))
    assert sample_beta(r, m, variance).hex() == float(np.cov(r, m, ddof=1)[0, 1] / variance).hex()
    assert np.isnan(downside_rms(np.array([np.nan, -.03])))
    raw = pd.Series([.02, np.nan, -.03, np.inf, -.05])
    finite = raw.replace([np.inf, -np.inf], np.nan).dropna()
    excess = finite - ((1.03 ** (1. / 252)) - 1.)
    deviation = float(np.sqrt(np.mean(np.square(np.minimum(excess.to_numpy(), 0.)))))
    expected = float(excess.mean() / deviation * math.sqrt(252))
    assert sortino_ratio(raw, .03).hex() == expected.hex()


def test_fractional_tail_and_fill_metrics(tmp_path):
    metrics = return_metrics([-.10, .02, .01, 0.])
    assert metrics['cvar95'] == pytest.approx(.1)
    assert metrics['cvar99'] == pytest.approx(.1)
    dates = pd.date_range('2020-01-01', periods=3, freq='h', tz='UTC')
    bars = {'BTC': pd.DataFrame({'open': [100, 105, 110], 'close': [100, 105, 110]}, index=dates)}
    fills = pd.DataFrame([
        dict(timestamp=dates[0], symbol='BTC', quantity=2., price=101., reference_price=100., side='BUY', reason='target'),
        dict(timestamp=dates[2], symbol='BTC', quantity=2., price=109., reference_price=110., side='SELL', reason='final_liquidation')])
    daily = pd.DataFrame({'return': [.001, .002], 'gross': [.5, 0.]}, index=dates[[0, 2]])
    hourly = pd.DataFrame({'phase': ['open'] * 3, 'gross': [0., 200., 210.], 'equity': [1000., 1000., 1000.]}, index=dates)
    hourly['entry_collateral'], hourly['pending'] = [0., 202., 202.], 0.
    result = dict(daily=daily, fills=fills, hourly=hourly, residuals={}, metrics={'fees': 1., 'funding': -2.})
    measured = execution_metrics(result, bars, 1000.)
    assert measured['holding_duration_hours'] == 2.
    assert measured['slippage_usdt'] == 4.
    assert measured['turnover_notional_usdt'] == 420.
    assert measured['max_exposure'] == .21
    _write(tmp_path / 'metrics.json', measured)
    assert json.loads((tmp_path / 'metrics.json').read_text())['funding'] == -2.

def test_hourly_mean_not_weighted_by_execution_event_count():
    dates = pd.date_range('2020-01-01', periods=3, freq='h', tz='UTC')
    daily = pd.DataFrame({'return': [.001, .002], 'gross': [.2, .4]}, index=dates[[0, 2]])
    hourly = pd.DataFrame(dict(timestamp=[dates[0], dates[0], dates[0], dates[0], dates[1], dates[2]], phase=['open', 'submit', 'fill', 'funding', 'open', 'open'], gross=[0., 800., 900., 700., 200., 400.], equity=1000.)).set_index('timestamp')
    hourly['entry_collateral'], hourly['pending'] = [0., 800., 900., 700., 200., 400.], 0.
    result = dict(daily=daily, fills=pd.DataFrame(), hourly=hourly, residuals={}, metrics=dict(fees=0., funding=0.))
    targets = pd.DataFrame({'BTC': [.5]}, index=[dates[0]-pd.Timedelta(hours=1)])
    metrics = execution_metrics(result, {'BTC': pd.DataFrame()}, 1000., targets)
    assert metrics['mean_exposure'] == pytest.approx(.2)
    assert metrics['max_exposure'] == pytest.approx(.9)
    assert metrics['exposure_hours'] == 3
    assert metrics['exposure_utilization'] == pytest.approx(.4)
