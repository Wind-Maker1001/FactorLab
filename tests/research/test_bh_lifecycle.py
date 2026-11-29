"""Synthetic collateral, settlement and terminal-event lifecycle coverage."""
import pandas as pd
import pytest

from factorlab.research.multi_mechanism_execution import replay


def fixture(prices=(100.,100.,100.,100.), rates=(), volume=10000.):
    grid = pd.date_range('2025-01-01', periods=len(prices), freq='h', tz='UTC')
    bars = {'X': pd.DataFrame({'open':prices, 'high':prices, 'low':prices,
        'close':prices, 'volume':volume}, index=grid)}
    funding = {'X':pd.DataFrame(rates, columns=['timestamp','rate','mark'])}
    rules = {'X':dict(stepSize='.001',minQty='.001',minNotional='0',tickSize='.01')}
    warmup = grid[0]-pd.Timedelta(hours=1)
    bars['X'] = pd.concat([bars['X'].iloc[[0]].set_axis([warmup]),bars['X']])
    return grid,bars,funding,rules


def simulate(data, gross=.8, lifecycle='BH-B', **kwargs):
    grid,bars,funding,rules = data
    weights = pd.DataFrame({'X':[gross]},index=[grid[0]-pd.Timedelta(hours=1)])
    return replay(bars,weights,funding,rules,grid[0],grid[-1],capital=1000,
        fee_rate=.001,slippage_bps=0,participation=1,lifecycle=lifecycle,**kwargs)


def test_true_final_close_and_exact_tie_funding():
    data = fixture()
    grid = data[0]
    data[2]['X'] = pd.DataFrame({'timestamp':[grid[0],grid[-1]+pd.Timedelta(hours=1)],
        'rate':[.1,.01], 'mark':[100.,100.]})
    result = simulate(data)
    assert result['metrics']['funding'] == pytest.approx(-8.)
    assert pd.Timestamp(result['fills'].iloc[-1].timestamp) == grid[-1]+pd.Timedelta(hours=1)
    assert result['terminal']['cash'] == pytest.approx(990.4)
    assert result['terminal']['equity'] == pytest.approx(result['terminal']['cash'])


def test_default_preserves_residual_and_economic_mark():
    data = fixture(prices=(100.,50.,40.,30.))
    data[2]['X'] = pd.DataFrame({'timestamp':[data[0][1]],'rate':[.5],'mark':[100.]})
    result = simulate(data, gross=1., lifecycle='BH-A')
    assert result['terminal']['termination'] == 'default_with_liability'
    assert result['residuals']['X'] > 0
    assert result['terminal']['unrealized'] < 0
    assert len(result['fills']) == 1
    assert result['terminal']['equity'] == pytest.approx(result['daily'].equity.iloc[-1])


def test_funding_breaches_buffer_then_values_postdefault_obligation():
    data = fixture()
    grid = data[0]
    data[2]['X'] = pd.DataFrame({'timestamp':[grid[1],grid[2]],
        'rate':[.3,.01], 'mark':[100.,100.]})
    result = simulate(data)
    settlements = [row for row in result['snapshots'] if row['phase']=='funding']
    assert len(settlements) == 2
    assert settlements[0]['available'] == pytest.approx(-40.8)
    assert settlements[1]['available'] == pytest.approx(-48.8)
    assert result['terminal']['funding'] == pytest.approx(-248.)
    assert result['terminal']['cash'] == pytest.approx(751.2)
    assert result['terminal']['account_status'] == 'terminated_residual_obligation_valuation_only'
    assert pd.Timestamp(result['terminal']['default_timestamp']) == grid[1]
    assert result['fills'].side.tolist() == ['BUY']
    assert result['daily'].valuation_only.iloc[-1]
    assert not result['daily'].investable_return.iloc[-1]
    assert pd.isna(result['daily']['return'].iloc[-1])
    assert not any(row['phase'].startswith('failed_') for row in result['snapshots'])


def test_midnight_default_preserves_preceding_daily_investability():
    data = fixture(prices=(100.,)*26)
    midnight = data[0][24]
    data[2]['X'] = pd.DataFrame({'timestamp':[midnight], 'rate':[.3], 'mark':[100.]})
    result = simulate(data)
    daily = result['daily']
    assert len(daily) == 2
    assert daily.investable_return.iloc[0]
    assert not daily.valuation_only.iloc[0]
    assert pd.notna(daily['return'].iloc[0])
    assert daily.funding.iloc[0] == 0
    assert not daily.investable_return.iloc[1]
    assert daily.valuation_only.iloc[1]
    assert pd.isna(daily['return'].iloc[1])
    assert daily.funding.iloc[1] == pytest.approx(-240.)


def test_multiasset_default_does_not_attempt_illegal_first_sale():
    grid,bars,funding,rules = fixture(prices=(100.,40.,30.,20.))
    bars['Y'] = bars['X'].copy()
    rules['Y'] = rules['X'].copy()
    funding['X'] = pd.DataFrame({'timestamp':[grid[1]],'rate':[1.],'mark':[100.]})
    funding['Y'] = pd.DataFrame(columns=['timestamp','rate','mark'])
    weights = pd.DataFrame({'X':[.5],'Y':[.5]},index=[grid[0]-pd.Timedelta(hours=1)])
    result = replay(bars,weights,funding,rules,grid[0],grid[-1],capital=1000,
        fee_rate=.001,slippage_bps=0,participation=1,lifecycle='BH-A')
    assert result['terminal']['termination'] == 'default_with_liability'
    assert result['terminal']['equity'] < 0
    assert set(result['residuals']) == {'X','Y'}
    assert result['fills'].side.eq('BUY').all()
    assert not result['daily'].investable_return.iloc[-1]
    assert not any(row['phase'].startswith('failed_') for row in result['snapshots'])


def test_buffer_trigger_only_reduces_and_pays_costs():
    data = fixture()
    data[2]['X'] = pd.DataFrame({'timestamp':[data[0][1]],'rate':[.15],'mark':[100.]})
    result = simulate(data)
    assert (result['fills'].side.eq('BUY')).sum() == 1
    assert result['fills'].reason.eq('buffer_reduction').any()
    reduction = [r for r in result['snapshots'] if r['phase']=='after_fill' and r['reason']=='buffer_reduction']
    assert reduction[-1]['available'] >= 200
    assert result['metrics']['fees'] > 0


def test_partial_final_exit_has_actual_residual_nav():
    data = fixture(volume=1.)
    data[1]['X'].iloc[0, data[1]['X'].columns.get_loc('volume')] = 10000.
    result = simulate(data,fill_ratio=.5)
    assert result['residuals']
    assert result['terminal']['termination'] == 'residual_inventory'
    assert result['terminal']['equity'] == pytest.approx(result['daily'].equity.iloc[-1])


def test_intrabar_millisecond_settlement_precedes_later_close():
    data = fixture()
    settlement = data[0][1]+pd.Timedelta(milliseconds=123)
    data[2]['X'] = pd.DataFrame({'timestamp':[settlement], 'rate':[.01], 'mark':[100.]})
    result = simulate(data)
    funding = next(row for row in result['snapshots'] if row['phase']=='funding')
    assert pd.Timestamp(funding['timestamp']) == settlement
    assert result['metrics']['funding'] == pytest.approx(-8.)
    times = pd.to_datetime([row['timestamp'] for row in result['snapshots']],utc=True)
    assert times.is_monotonic_increasing


def test_study_runs_independent_daily_audit(tmp_path, monkeypatch):
    import json
    from factorlab.research import multi_mechanism_bh as study
    grid,bars,funding,rules = fixture()
    monkeypatch.setattr(study,'load_panel',lambda path,definition:(bars,funding))
    definition = dict(symbols=['X'], rules=rules, initial_capital_usdt=1000,
        bh_lifecycle={'frozen':True}, execution=dict(fee_rate=.001,slippage_bps=0,participation=1),
        folds=[dict(id='fold-01',test=[str(grid[0]),str(grid[-1]+pd.Timedelta(hours=1))])],
        cost_cases=[dict(id='base',fee_multiplier=1,slippage_multiplier=1,capacity_multiplier=1,fill_ratio=1,delay_bars=0)])
    path = tmp_path/'definition.json'
    path.write_text(json.dumps(definition))
    report = study.run_study(path,tmp_path/'unused',tmp_path/'output','synthetic')
    assert report['cells'] == 2
    audit = json.loads((tmp_path/'output'/'audits.json').read_text())
    assert all(row['passed'] and row['daily_audit_passed'] for row in audit)


def test_diagnostic_residual_excludes_post_finalopen_funding(tmp_path, monkeypatch):
    import json
    from factorlab.research import multi_mechanism_bh as study
    grid,bars,funding,rules = fixture(volume=1.)
    bars['X'].iloc[0,bars['X'].columns.get_loc('volume')] = 10000.
    funding['X'] = pd.DataFrame({'timestamp':[grid[-1],grid[-1]+pd.Timedelta(minutes=30),grid[-1]+pd.Timedelta(hours=1)],
        'rate':[-.001,.2,.3], 'mark':[100.,100.,100.]})
    monkeypatch.setattr(study,'load_panel',lambda path,definition:(bars,funding))
    definition = dict(symbols=['X'], rules=rules, initial_capital_usdt=1000,
        bh_lifecycle={'frozen':True}, execution=dict(fee_rate=.001,slippage_bps=0,participation=1),
        folds=[dict(id='fold-01',test=[str(grid[0]),str(grid[-1]+pd.Timedelta(hours=1))])],
        cost_cases=[dict(id='base',fee_multiplier=1,slippage_multiplier=1,capacity_multiplier=1,fill_ratio=1,delay_bars=0)])
    path = tmp_path/'definition.json'
    path.write_text(json.dumps(definition))
    output = tmp_path/'output'
    report = study.run(path,tmp_path/'unused',output,diagnostic=True)
    assert report['cells'] == 1
    audit = json.loads((output/'audits.json').read_text())[0]
    assert audit['passed'] and audit['daily_audit_passed']
    assert audit['funding'] == pytest.approx(.999)
    terminal = json.loads((output/'fold-01'/'base'/'original-BH'/'terminal.json').read_text())
    assert terminal['termination'] == 'residual_inventory'


def test_legacy_default_timing_and_observer():
    data = fixture()
    observed = []
    result = simulate(data,lifecycle=None,observer=observed.append)
    assert pd.Timestamp(result['fills'].iloc[-1].timestamp) == data[0][-1]
    assert len([row for row in observed if row['phase']=='open']) == len(data[0])
    assert result['fills'].slippage_usdt.sum() == 0
