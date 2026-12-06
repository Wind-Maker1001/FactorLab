"""Independent numerical and counterexample tests for credit primitives."""
import numpy as np
import pandas as pd
import pytest

from factorlab.research.credit_risk.survival import analyze_survival
from factorlab.research.credit_risk.ratings import analyze_ratings
from factorlab.research.credit_risk.portfolio import analyze_portfolio
from factorlab.research.credit_risk.financial import analyze_financials


def survival_frame():
    return pd.DataFrame(dict(origin=['2020-01-01'] * 6, entry=[0.] * 6,
                             duration=[1., 2., 3., 4., 5., 6.], event=[1, 2, 0, 1, 2, 0]))


def evidenced_survival(data):
    data = data.copy()
    data['origin'] = pd.to_datetime(data.origin, utc=True)
    endpoint = data.origin + pd.to_timedelta(data.duration, unit='D')
    data['event_time'] = endpoint
    data['censor_time'] = endpoint
    data['known_at'] = endpoint
    data['source'] = 'exhaustive endpoint registry'
    return data


SURVIVAL_OPTIONS = dict(origin_col='origin', entry_col='entry', duration_col='duration',
                        event_col='event', source_col='source', event_time_col='event_time',
                        censor_time_col='censor_time', known_at_col='known_at', as_of='2021-01-01T00:00Z')


def survival(data, **kwargs):
    return analyze_survival(evidenced_survival(data), **SURVIVAL_OPTIONS, **kwargs)


def test_competing_incidence_matches_statsmodels_not_one_minus_km():
    from statsmodels.duration.survfunc import CumIncidenceRight
    data = survival_frame()
    result = survival(data, competing_events=[2])
    expected = CumIncidenceRight(data.duration, data.event)
    np.testing.assert_allclose(result['tables']['cumulative_incidence'].target_cif, expected.cinc[0])
    assert result['tables']['cumulative_incidence'].target_cif.iloc[-1] < 1 - result['tables']['survival'].survival.iloc[-1]


def test_delayed_entry_survival_matches_mature_library():
    from statsmodels.duration.survfunc import SurvfuncRight
    data = survival_frame()
    data.event = [1, 0, 0, 1, 0, 0]
    data.entry = [0., 0., 1.5, 1., 2., 0.]
    result = survival(data)
    expected = SurvfuncRight(data.duration, data.event, entry=data.entry)
    np.testing.assert_allclose(result['tables']['survival'].survival, expected.surv_prob)


def test_delayed_competing_cif_and_zero_events_not_fabricated():
    data = survival_frame()
    data.entry = .5
    result = survival(data, competing_events=[2])
    assert result['status'] == 'DATA_LIMITED'
    assert 'cumulative_incidence' not in result['tables']
    data.event = 0
    result = survival(data)
    assert result['status'] == 'DATA_LIMITED'
    assert result['tables'] == {}


def test_cause_specific_cox_matches_phreg():
    from statsmodels.duration.hazard_regression import PHReg
    rng = np.random.default_rng(21)
    x = rng.normal(size=90)
    data = pd.DataFrame(dict(origin=['2020-01-01'] * 90, entry=0.,
                             duration=rng.exponential(np.exp(-.4*x)),
                             event=rng.choice([0, 1, 2], 90), x=x))
    result = survival(data, competing_events=[2], covariates=['x'])
    fit = PHReg(data.duration, data[['x']], status=data.event == 1, entry=data.entry).fit()
    np.testing.assert_allclose(result['tables']['coefficients'].log_hazard_ratio, fit.params)
    assert result['metadata']['cox_estimand'] == 'cause_specific_hazard_not_PD'


def rating_frame():
    return pd.DataFrame(dict(issuer=['a', 'b', 'c', 'd'], start=['2020-01-01T00:00Z']*4,
                             end=['2020-12-31T00:00Z']*4, initial=['A', 'A', 'A', 'D'],
                             final=['A', 'D', 'withdrawn', 'D'],
                             start_known=['2019-12-31T00:00Z']*4,
                             end_known=['2021-01-01T00:00Z']*4,
                             coverage_start=['2020-01-01T00:00Z']*4,
                             coverage_end=['2020-12-31T00:00Z']*4,
                             coverage_known=['2021-01-01T00:00Z']*4, source='rating registry'))


def ratings(data):
    return analyze_ratings(data, issuer_col='issuer', start_col='start', end_col='end',
                           start_rating_col='initial', end_rating_col='final',
                           scale=['A', 'D'], default_rating='D', horizon_days=365,
                           start_known_at_col='start_known', end_known_at_col='end_known',
                           source_col='source', coverage_start_col='coverage_start',
                           coverage_end_col='coverage_end', coverage_known_at_col='coverage_known',
                           as_of='2021-01-02T00:00Z')


def test_rating_denominator_and_absorbing_default():
    data = rating_frame()
    result = ratings(data)
    assert result['tables']['transitions'].loc['A', 'D'] == .5
    assert result['status'] == 'DATA_LIMITED'
    assert result['tables']['coverage'].unknown_or_exit_pairs.sum() == 1
    data.loc[3, 'final'] = 'A'
    with pytest.raises(ValueError, match='absorbing'):
        ratings(data)


def test_ratings_reject_mixed_horizons():
    data = rating_frame()
    data.loc[0, 'end'] = '2020-12-30T00:00Z'
    with pytest.raises(ValueError, match='fixed horizon'):
        ratings(data)


def test_user_sourced_expected_loss_and_scenarios():
    data = pd.DataFrame(dict(issuer=['a', 'b'], pd=[.1, .2], lgd=[.4, .5], ead=[100., 200.],
                             stress=[.2, .4], industry=['a', 'b']))
    result = analyze_portfolio(data, issuer_col='issuer', currency='CNY', horizon_days=365,
                               pd_col='pd', lgd_col='lgd', ead_col='ead',
                               pd_source='user model', lgd_source='contract', ead_source='ledger',
                               scenario_pd_cols={'stress': 'stress'}, industry_col='industry')
    assert result['tables']['summary'].expected_loss.iloc[0] == pytest.approx(24.)
    assert result['tables']['scenarios'].expected_loss.iloc[0] == pytest.approx(48.)
    assert result['tables']['summary'].issuer_hhi.iloc[0] == pytest.approx(5/9)
    with pytest.raises(ValueError, match='provenance'):
        analyze_portfolio(data, issuer_col='issuer', currency='CNY', horizon_days=365,
                               pd_col='pd', lgd_col='lgd', ead_col='ead',
                          pd_source='', lgd_source='contract', ead_source='ledger')


def test_issuer_concentration_aggregates_bonds_and_rejects_mixed_units():
    data = pd.DataFrame(dict(issuer=['a', 'a', 'b'], pd=[.1]*3,
                             lgd=[.4]*3, ead=[50., 50., 100.]))
    options = dict(issuer_col='issuer', currency='CNY', horizon_days=365,
                   pd_col='pd', lgd_col='lgd', ead_col='ead',
                   pd_source='user assumption', lgd_source='contract', ead_source='ledger')
    result = analyze_portfolio(data, **options)
    assert result['tables']['summary'].issuer_hhi.iloc[0] == .5
    assert len(result['tables']['concentration']) == 2
    data['currency'] = ['CNY', 'USD', 'CNY']
    with pytest.raises(ValueError, match='currency'):
        analyze_portfolio(data, **options)
    data['currency'] = 'CNY'
    data['horizon_days'] = [365, 180, 365]
    with pytest.raises(ValueError, match='horizons'):
        analyze_portfolio(data, **options)


def test_rating_evidence_required_and_point_in_time():
    data = rating_frame()
    data['final'] = ['A', 'D', 'A', 'D']
    assert ratings(data)['status'] == 'OK'
    data.loc[0, 'start_known'] = '2020-01-02T00:00Z'
    result = ratings(data)
    assert result['status'] == 'DATA_LIMITED'
    assert result['metadata']['evidence_missing_pairs'] == 1
    assert result['tables']['counts'].to_numpy().sum() == 3
    result = ratings(data.drop(columns='source'))
    assert result['tables']['counts'].to_numpy().sum() == 0
    assert result['status'] == 'DATA_LIMITED'


def test_survival_rejects_naive_origin_and_unverified_endpoints():
    data = evidenced_survival(survival_frame())
    data['origin'] = '2020-01-01'
    with pytest.raises(ValueError, match='timezone'):
        analyze_survival(data, **SURVIVAL_OPTIONS, competing_events=[2])
    data = evidenced_survival(survival_frame())
    data.loc[0, 'source'] = None
    result = analyze_survival(data, **SURVIVAL_OPTIONS, competing_events=[2])
    assert result['status'] == 'DATA_LIMITED'
    assert result['metadata']['evidence_missing_rows'] == 1
    data.loc[1, 'event_time'] = pd.Timestamp('2020-01-05T00:00Z')
    with pytest.raises(ValueError, match='duration'):
        analyze_survival(data, **SURVIVAL_OPTIONS, competing_events=[2])


def test_altman_domain_missing_fields_and_denominators():
    data = pd.DataFrame(dict(ca=[40., 40.], cl=[20., 20.], assets=[100., 0.],
                             liabilities=[50., 50.], re=[10., 10.], ebit=[15., 15.],
                             equity=[80., 80.], sales=[120., 120.]))
    columns = dict(current_assets='ca', current_liabilities='cl', total_assets='assets',
                   total_liabilities='liabilities', retained_earnings='re', ebit='ebit',
                   market_equity='equity', sales='sales')
    result = analyze_financials(data, columns=columns, units='consistent_currency',
                                model='altman_public_manufacturing', domain='public_manufacturing')
    assert result['tables']['scores'].altman_z.iloc[0] == pytest.approx(1.2*.2+1.4*.1+3.3*.15+.6*1.6+1.2)
    assert pd.isna(result['tables']['scores'].altman_z.iloc[1])
    assert result['status'] == 'DATA_LIMITED'
    del columns['market_equity']
    missing = analyze_financials(data, columns=columns, units='consistent_currency',
                                 model='altman_public_manufacturing', domain='public_manufacturing')
    assert missing['tables']['scores'].altman_z.isna().all()
    with pytest.raises(ValueError, match='domain'):
        analyze_financials(data, columns=columns, units='consistent_currency',
                           model='altman_public_manufacturing', domain='bank')
