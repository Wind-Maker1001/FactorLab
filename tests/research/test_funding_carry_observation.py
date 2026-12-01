import importlib.util
import json
from argparse import Namespace
from pathlib import Path
import sys
import types

import pandas as pd

from factorlab.dataset.identity import file_hash
from factorlab.research.cross_sectional_data import ResearchPanel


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
    monkeypatch.setitem(sys.modules, 'run_alpha_discovery', types.SimpleNamespace(
        make_targets=lambda panel, config: ({}, {name: target for name in (
            runner.STRATEGY, 'DYNAMIC_EQUAL_WEIGHT', 'DYNAMIC_INVERSE_VOLATILITY')}, None, [])))
    protocol = tmp_path / 'protocol'
    protocol.mkdir()
    config_path = script.parents[2] / 'configs/research/p15_r01_funding_carry.json'
    contract = dict(config=json.loads(config_path.read_text()), source_identity={}, original_config=dict(execution=dict(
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
