"""Causal score boundaries and the frozen registered-account study contract."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from factorlab.research import p16_liquidity_carry as study
from factorlab.research.cross_sectional_data import ResearchPanel


def panel():
    index = pd.date_range('2023-01-01', periods=1000, freq='h', tz='UTC')
    bars, funding = {}, {}
    for i, symbol in enumerate(('AAA', 'BBB', 'CCC')):
        bars[symbol] = pd.DataFrame(dict(close=np.full(len(index), 100.),
            high=101., low=99., volume=10., quote_volume=float(i+1)), index=index)
        funding[symbol] = pd.DataFrame(dict(timestamp=index[::8], rate=.001*(i+1), mark=100.))
    return ResearchPanel(bars, funding, {}, [])


def test_liquidity_lag_and_average_ties():
    data = panel()
    data.bars['BBB']['quote_volume'] = data.bars['AAA']['quote_volume']
    allowed = data.field('close').notna()
    values, _, _ = study.scores(data, allowed)
    low = values['liquidity_only']
    assert low.iloc[719].isna().all()
    assert low.iloc[720]['AAA'] == low.iloc[720]['BBB'] == .5
    assert low.iloc[720]['CCC'] == 0
    pd.testing.assert_frame_equal(values[study.CANDIDATE], values['negative_funding_sum_168'] * low)
    data.bars['AAA'].loc[low.index[800], 'quote_volume'] = 1e20
    altered, _, _ = study.scores(data, allowed)
    pd.testing.assert_series_equal(low.iloc[800], altered['liquidity_only'].iloc[800])
    assert altered['liquidity_only'].iloc[801]['AAA'] == 0


def test_future_observations_cannot_change_past_scores():
    data = panel()
    allowed = data.field('close').notna()
    before, _, _ = study.scores(data, allowed)
    boundary = allowed.index[850]
    for frame in data.bars.values():
        frame.loc[frame.index > boundary, ['quote_volume', 'close']] *= 1000
    for events in data.funding.values():
        events.loc[events.timestamp > boundary + pd.Timedelta(hours=1), 'rate'] = 123
    after, _, _ = study.scores(data, allowed)
    for name in study.NAMES:
        pd.testing.assert_frame_equal(before[name].loc[:boundary], after[name].loc[:boundary])


def test_missing_funding_is_not_zero_filled():
    data = panel()
    data.funding['AAA'].loc[100, 'rate'] = np.nan
    allowed = data.field('close').notna()
    values, _, _ = study.scores(data, allowed)
    assert values['negative_funding_sum_168'].loc[allowed.index[801]:, 'AAA'].isna().all()
    assert values[study.CANDIDATE].loc[allowed.index[801]:, 'AAA'].isna().all()


def test_ineligible_assets_do_not_enter_liquidity_rank():
    data = panel()
    allowed = data.field('close').notna()
    allowed['CCC'] = False
    values, _, _ = study.scores(data, allowed)
    assert values['liquidity_only'].iloc[800]['AAA'] == .5
    assert values['liquidity_only']['CCC'].isna().all()


def test_freeze_precedes_computation_and_binds_sources(tmp_path, monkeypatch):
    root = tmp_path/'repo'
    config_dir = root/'configs'/'research'
    config_dir.mkdir(parents=True)
    original = json.loads((Path(__file__).resolve().parents[2]/'configs/research/p14_04_alpha_discovery.json').read_text())
    original['data']['symbols'] = ['AAA']
    (config_dir/'original.json').write_text(json.dumps(original))
    protocol = dict(original_config='configs/research/original.json',
        liquidity_carry=dict(id=study.CANDIDATE, controls=study.CONTROLS, windows=original['windows']),
        inference=original['inference'], primary_family=dict(size=18))
    config = config_dir/'p16.json'
    config.write_text(json.dumps(protocol))
    data = tmp_path/'data'
    (data/'AAA').mkdir(parents=True)
    (data/'qualification_manifest.json').write_text(json.dumps(dict(symbols={'AAA': {}})))
    for name in ('bars_1h.parquet', 'funding.parquet'):
        (data/'AAA'/name).write_bytes(b'frozen-input')
    monkeypatch.setattr(study, 'scores', lambda *_: pytest.fail('freeze computed candidate'))
    output = tmp_path/'study'
    contract = study.freeze(config, data, output, 'a230ced')
    assert contract['protocol'] == json.loads(config.read_text())
    assert contract['config']['primary_family']['size'] == 18
    with pytest.raises(FileExistsError):
        study.freeze(config, data, output, 'a230ced')
    (data/'AAA'/'funding.parquet').write_bytes(b'revised')
    with pytest.raises(ValueError, match='Frozen input changed'):
        study.inputs(output)


def test_missing_accounts_retain_all_primary_cells(tmp_path):
    output = tmp_path/'study'
    (output/'registered').mkdir(parents=True)
    inference = dict(hac_lags=20, bootstrap_block_days=20, bootstrap_repetitions=2000)
    config = dict(inference=inference, windows={w: ['2023-01-01T00:00:00Z', '2023-04-01T00:00:00Z'] for w in study.WINDOWS})
    (output/'contract.json').write_text(json.dumps(dict(config=config)))
    for window in study.WINDOWS:
        for name in study.NAMES:
            (output/'registered'/(window+'--'+name+'.json')).write_text(json.dumps(dict(replays=[])))
    result = study.report(output, tmp_path/'results')
    assert len(result['primary']) == 6
    assert result['primary_family_size'] == 18
    assert all(row['status'] == 'MISSING_ACCOUNT' for row in result['primary'])
    assert result['holm_status'] == 'PENDING_COMBINED_THREE_LINE_FAMILY'


def test_report_uses_independent_audit_and_completed_day_labels(tmp_path, monkeypatch):
    from factorlab.research import cross_sectional_remediation, multi_mechanism
    output, results = tmp_path/'study', tmp_path/'results'
    (output/'registered').mkdir(parents=True)
    config = dict(inference=dict(hac_lags=20, bootstrap_block_days=20,
        bootstrap_repetitions=2000), windows={w: ['2023-01-01T00:00:00Z',
        '2023-04-01T00:00:00Z'] for w in study.WINDOWS})
    (output/'contract.json').write_text(json.dumps(dict(config=config)))
    monkeypatch.setattr(multi_mechanism, 'load_panel', lambda *_: ({}, {}))
    audits = []
    def audit(capture, *_):
        audits.append(capture)
        return dict(passed=True)
    monkeypatch.setattr(cross_sectional_remediation, 'audit_capture', audit)
    index = pd.date_range('2023-01-01 23:00', periods=90, freq='D', tz='UTC')
    for window in study.WINDOWS:
        for name in study.NAMES:
            task = window+'--'+name
            row = dict(id=task, case=dict(id='base'))
            (output/'registered'/(task+'.json')).write_text(json.dumps(dict(replays=[row])))
            capture = results/task/'captures'/'0'
            capture.mkdir(parents=True)
            (results/task/'cross-sectional-replays.json').write_text(json.dumps(dict(paths=[dict(id=task)])))
            pd.DataFrame({'return': np.sin(np.arange(90))*.001 +
                (.001 if name == study.CANDIDATE else 0)}, index=index).to_csv(capture/'daily.csv')
    result = study.report(output, results)
    assert len(audits) == 9
    assert all(row['valid_dates'] == 90 for row in result['primary'])
    assert all(row['coverage'] == 1 for row in result['primary'])
    assert all(row['mean'] == pytest.approx(.001) for row in result['primary'])


def test_export_preserves_each_explicit_rebalance_schedule(tmp_path, monkeypatch):
    data = panel()
    original = json.loads((Path(__file__).resolve().parents[2]/'configs/research/p14_04_alpha_discovery.json').read_text())
    original['windows'] = {w: ['2023-02-01T00:00:00Z', '2023-02-03T00:00:00Z'] for w in study.WINDOWS}
    contract = dict(config=original, code_commit='a230ced')
    (tmp_path/'contract.json').write_text(json.dumps(contract))
    monkeypatch.setattr(study, 'inputs', lambda _: (contract, data))
    monkeypatch.setattr(study, 'eligibility', lambda panel, **_: panel.field('close').notna())
    decisions = data.field('close').index[::24]
    count = iter((1, 2, 3))
    monkeypatch.setattr(study, 'signed_targets', lambda score, *_: pd.DataFrame(.1, index=decisions[::next(count)], columns=score.columns))
    def prepared(*_):
        index = pd.date_range('2023-02-01', periods=48, freq='h', tz='UTC')
        bars = {s: frame.reindex(index).assign(open=100)[['open', 'high', 'low', 'close', 'volume']] for s, frame in data.bars.items()}
        return bars, data.funding, {s: {} for s in bars}, [dict(symbol=s, status='CONDITIONAL_EXECUTABLE') for s in bars]
    monkeypatch.setattr(study, 'prepare_execution_panel', prepared)
    manifest = json.loads(study.export(tmp_path, workers=2).read_text())
    assert len(manifest['tasks']) == 9
    for i, name in enumerate(study.NAMES):
        with np.load(tmp_path/'registered'/('test--'+name+'.npz')) as arrays:
            assert len(arrays['target_timestamps']) == len(decisions[::i+1])
    for task in manifest['tasks']:
        assert all(name != 'captures' for name in task['outputs'])
        assert task['parameters']['workers'] == 2
