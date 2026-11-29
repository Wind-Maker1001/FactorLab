"""Calendar and origin-inclusive risk checks for supplemental comparisons."""
import importlib.util
from pathlib import Path

import json

import numpy as np
import pandas as pd
import pytest


_PATH = Path(__file__).resolve().parents[2] / 'tools/research/compare_p11_03_benchmarks.py'
_SPEC = importlib.util.spec_from_file_location('p11_benchmark_comparison', _PATH)
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)


def test_origin_loss_is_included_in_drawdown():
    result = _MODULE.return_metrics([-.1, .05])
    assert result['max_drawdown'] == pytest.approx(.1)
    assert result['net_return'] == pytest.approx(-.055)


def test_terminated_benchmark_keeps_calendar_without_investment_inference(tmp_path, monkeypatch):
    original, supplement = tmp_path/'original', tmp_path/'supplement'
    original.mkdir()
    supplement.mkdir()
    dates = pd.date_range('2020-01-01', periods=600, freq='D', tz='UTC')
    cases = ['base', 'double_cost', 'execution_stress']
    locks, rows = [], []
    for fold in range(10):
        name = f'fold-{fold}'
        locks.append(dict(fold=dict(id=name), finalists=['one', 'two', 'three', 'four']))
        window = dates[fold*60:(fold+1)*60]
        for case in cases:
            for candidate in locks[-1]['finalists']:
                root = original/name/f'{candidate}-{case}'
                root.mkdir(parents=True)
                pd.DataFrame({'return': 0.}, index=window).to_csv(root/'daily.csv')
            for benchmark in ['BH-A', 'BH-B']:
                for i, date in enumerate(window):
                    default = benchmark == 'BH-A' and i >= 20
                    rows.append(dict(benchmark=benchmark, case=case, fold=name,
                        date=date, strategy_return=np.nan if default else 0.,
                        valuation_return=0., investable_return=not default,
                        valuation_only=default, equity=10000.))
    (original/'folds.json').write_text(json.dumps(locks))
    pd.DataFrame(rows).to_csv(supplement/'daily-returns.csv', index=False)
    contract = Path(__file__).resolve().parents[2]/'configs/research/p11_03_f02_comparison_frozen.json'
    monkeypatch.setattr(_MODULE, 'paired_evidence', lambda *args: {'synthetic': True})
    monkeypatch.setattr(_MODULE, 'objective', lambda *args: 0.)
    output = tmp_path/'comparison'
    _MODULE.compare(original, supplement, output, contract)
    result = json.loads((output/'paired-comparisons.json').read_text())
    assert len(result['comparisons']) == 30
    terminated = [r for r in result['comparisons'] if r['benchmark'] == 'BH-A']
    assert all(r['status'] == 'NONINVESTABLE_TERMINATED_BENCHMARK' for r in terminated)
    streams = pd.read_csv(output/'daily-returns.csv')
    assert len(streams.loc[streams.book.eq('BH-A')]) == 1800
    valuations = pd.read_csv(output/'benchmark-valuation.csv')
    assert valuations.loc[valuations.benchmark.eq('BH-A'), 'valuation_only_days'].eq(40).all()
