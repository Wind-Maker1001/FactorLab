import importlib.util
import json
from argparse import Namespace
from pathlib import Path
import sys

import pandas as pd
import pytest

from factorlab.dataset.identity import file_hash
from factorlab.research.cross_sectional_data import ResearchPanel


def configuration():
    return dict(strategy='synthetic_strategy', primary_family=dict(
        metrics=['return', 'equal_weight_excess', 'inverse_volatility_excess'], p_max=.05),
        inference=dict(hac_lags=2, bootstrap_block_days=3, bootstrap_repetitions=100,
                       random_seed=17, confidence_level=.95, min_valid_days=6),
        candidate_gate=dict(minimum_fresh_complete_days=5))


def test_observation_entry_extends_inventory_with_bound_vintages(tmp_path, monkeypatch):
    script = Path(__file__).resolve().parents[2] / 'tools/research/run_funding_carry.py'
    spec = importlib.util.spec_from_file_location('funding_carry_runner_test', script)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    start = pd.Timestamp('2024-01-02', tz='UTC')
    grid = pd.date_range(start-pd.Timedelta(hours=1), periods=6, freq='h')
    bars = {s: pd.DataFrame(dict(open=100., high=100., low=100., close=100., volume=10000.), index=grid)
            for s in ['A', 'B']}
    filters = [dict(filterType='MARKET_LOT_SIZE', stepSize='.01', minQty='.01'),
               dict(filterType='MIN_NOTIONAL', notional='1'),
               dict(filterType='PRICE_FILTER', tickSize='.01')]
    funding = {s: pd.DataFrame({'timestamp': pd.DatetimeIndex([], tz='UTC'),
                                'rate': pd.Series(dtype=float), 'mark': pd.Series(dtype=float)}) for s in bars}
    panel = ResearchPanel(bars, funding, {s: {'contract': {'filters': filters}} for s in bars}, [])
    monkeypatch.setattr(runner, 'load_public_panel', lambda *a, **k: panel)
    target = pd.DataFrame(dict(A=[.4, .4], B=[-.4, -.4]),
        index=[start-pd.Timedelta(hours=1), start])
    import factorlab.research.alpha_discovery as alpha
    monkeypatch.setattr(alpha, 'make_targets', lambda panel, config: (
        {}, {name: target for name in ('synthetic_strategy',
            'DYNAMIC_EQUAL_WEIGHT', 'DYNAMIC_INVERSE_VOLATILITY')}, None, []))
    protocol = tmp_path / 'protocol'
    protocol.mkdir()
    contract = dict(config=configuration(), source_identity={}, original_config=dict(execution=dict(
        fee_rate=.0005, slippage_bps=3, participation=1), portfolio=dict(
        capital_usdt=10000, reserve_trigger=.1, reserve_restore=.2)))
    (protocol / 'prospective-contract.json').write_text(json.dumps(contract))
    activation = dict(data_root=str(tmp_path), independent_start_utc=start.isoformat())
    (protocol / 'activation.json').write_text(json.dumps(activation))
    first, second = tmp_path / 'first', tmp_path / 'second'
    runner.observe(Namespace(protocol=protocol, previous=None, version='v1',
        end=(start+pd.Timedelta(hours=2)).isoformat(), output=first))
    runner.observe(Namespace(protocol=protocol, previous=first, version='v2',
        end=(start+pd.Timedelta(hours=4)).isoformat(), output=second))
    pd.testing.assert_frame_equal(pd.read_csv(first / 'fills.csv'), pd.read_csv(second / 'fills.csv'))
    receipt = json.loads((second / 'observation.json').read_text())
    assert receipt['previous_observation_sha256'] == file_hash(first / 'observation.json')
    assert [v['version'] for v in receipt['input_vintages']] == ['v1', 'v2']
    assert receipt['fresh_complete_days'] == 0
    assert not json.loads((second / 'summary.json').read_text())['fully_liquidated']
    assert json.loads((second / 'evaluation.json').read_text())['fresh_complete_days'] == 0


@pytest.mark.parametrize(('hours', 'complete_days'), [(9, 0), (24, 1), (33, 1), (48, 2)])
def test_evaluation_excludes_incomplete_utc_days(tmp_path, hours, complete_days):
    script = Path(__file__).resolve().parents[2] / 'tools/research/evaluate_funding_carry.py'
    spec = importlib.util.spec_from_file_location('funding_carry_evaluator_test', script)
    evaluator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(evaluator)
    protocol, observation = tmp_path / 'protocol', tmp_path / 'observation'
    protocol.mkdir()
    observation.mkdir()
    (protocol / 'prospective-contract.json').write_text(json.dumps(
        dict(config=configuration())))
    start = pd.Timestamp('2026-12-01', tz='UTC')
    (observation / 'observation.json').write_text(json.dumps(dict(
        start_utc=start.isoformat(),
        end_exclusive_utc=(start + pd.Timedelta(hours=hours)).isoformat())))
    daily = pd.DataFrame({'return': [0.01, -0.02, 0.9]},
                         index=pd.date_range(start, periods=3, freq='D'))
    for root in (observation, *[observation / 'benchmarks' / name for name in (
            'DYNAMIC_EQUAL_WEIGHT', 'DYNAMIC_INVERSE_VOLATILITY')]):
        root.mkdir(parents=True, exist_ok=True)
        daily.to_csv(root / 'daily.csv')
    (observation / 'independent-audits.json').write_text(json.dumps(
        {'main': {'passed': True}}))
    output = tmp_path / 'evaluation.json'
    evaluator.evaluate(protocol, observation, output)
    result = json.loads(output.read_text())
    assert result['fresh_complete_days'] == complete_days
    assert len(result['primary_family']) == 3
    assert all(row['valid_dates'] == complete_days for row in result['primary_family'])
    expected_mean = None if complete_days == 0 else daily['return'].iloc[:complete_days].mean()
    if expected_mean is None:
        assert result['primary_family'][0]['mean'] is None
    else:
        assert result['primary_family'][0]['mean'] == pytest.approx(expected_mean)
