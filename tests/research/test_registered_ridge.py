"""Registered Ridge execution shares the offline CLI implementation."""
import json
from pathlib import Path

import pandas as pd
import pytest

from factorlab.experiments import ridge_workloads as ridge
from factorlab.experiments.research_batch import execute_task


FIXTURE = Path(__file__).resolve().parents[1] / 'fixtures/v179_v182_original/fixtures/target'


def test_registered_execution_matches_cli(tmp_path, monkeypatch, capsys):
    calls = []

    def train(close, market_index, **kwargs):
        calls.append((close, market_index, kwargs))
        return dict(models={'2024-01': dict(train_cutoff='2023-12-22',
                    effective_from_signal_date='2024-01-02')}, artifact_sha256='abc',
                    omit_sndk=False, covered_start='2020-01-01', covered_end='2024-01-31',
                    insufficient_months=[])

    monkeypatch.setattr('factorlab.strategies.qlib_blend_ridge.train_monthly_ridge_artifact', train)
    commits = []

    def build(**kwargs):
        commits.append(kwargs['code_commit'])
        return {'package_id': 'package'}

    monkeypatch.setattr('factorlab.strategies.v179_v182_runtime.build_v179_package', build)
    monkeypatch.setattr('factorlab.strategies.v179_v182_runtime.build_v182_package', build)
    params = dict(target_month='2024-01', generated_at='2024-02-01T00:00:00+00:00',
                  end='2024-01-31', build_packages=True)
    inputs = {symbol: symbol + '.parquet' for symbol in ridge.TICKERS}
    inputs['^SP500TR'] = 'benchmark.parquet'
    output = tmp_path / 'registered'
    output.mkdir()
    commit = 'a' * 40
    execute_task(dict(entry='v179_v182_ridge', parameters=params, inputs=inputs),
                 'cpu', output, FIXTURE, commit)
    cli_output = tmp_path / 'cli.json'
    assert ridge.main(['--market-dir', str(FIXTURE), '--benchmark', str(FIXTURE / 'benchmark.parquet'),
                       '--output', str(cli_output), '--end', params['end'],
                       '--generated-at', params['generated_at']]) == 0
    capsys.readouterr()
    pd.testing.assert_frame_equal(calls[0][0], calls[1][0])
    pd.testing.assert_series_equal(calls[0][1], calls[1][1])
    assert json.loads((output / 'ridge_artifact.json').read_text()) == json.loads(cli_output.read_text())
    assert calls[0][2] == calls[1][2]
    assert commits == [commit, commit]
    assert (output / 'report.json').is_file()
    params['target_month'] = '2024-02'
    with pytest.raises(ValueError, match='no fitted model'):
        ridge.run_registered_ridge(params, {key: FIXTURE / value for key, value in inputs.items()}, output, commit)


def test_manifest_and_resources():
    from factorlab.experiments.research_tasks import validate_manifest
    from factorlab.experiments.research_workloads import admission_task
    task = dict(id='ridge', entry='v179_v182_ridge',
                parameters=dict(target_month='2024-01', generated_at='2024-02-01T00:00:00Z'),
                inputs={symbol: symbol + '.parquet' for symbol in ridge.TICKERS},
                device='cpu', memory_budget_mb=4096, gpu_memory_limit_mb=None,
                timeout_seconds=300, outputs=['ridge_artifact.json', 'report.json'])
    task['inputs']['^SP500TR'] = 'benchmark.parquet'
    manifest = dict(schema_version=1, commit='a' * 40, timeout_seconds=600, budget_cu=0, tasks=[task])
    validate_manifest(manifest, FIXTURE)
    assert admission_task(task, FIXTURE)['parameters']['estimated_host_bytes'] > 512 * 1024**2
    manifest = dict(schema_version=1, commit='a' * 40, timeout_seconds=60, budget_cu=0, tasks=[task])
    validate_manifest(manifest, FIXTURE)
    task['device'] = 'local_gpu'
    with pytest.raises(ValueError, match='CPU-only'):
        validate_manifest(manifest)
    task['device'] = 'cpu'
    del task['inputs']['SNDK']
    with pytest.raises(ValueError, match='Unexpected or missing registered input'):
        validate_manifest(manifest)


def test_all_original_symbols_required(tmp_path):
    with pytest.raises(FileNotFoundError):
        ridge.load_frozen_market(tmp_path, FIXTURE / 'benchmark.parquet')
    with pytest.raises(ValueError, match='eight original'):
        ridge.run_registered_ridge(dict(target_month='2024-01', generated_at='2024-02-01T00:00:00Z'),
                                   {'^SP500TR': FIXTURE / 'benchmark.parquet'}, tmp_path, 'a' * 40)
