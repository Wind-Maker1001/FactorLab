import json
from pathlib import Path
from types import SimpleNamespace

from factorlab.research.model_benchmark.suite import run_suite


def test_resume_preserves_failures_and_uses_distinct_attempt_roots(tmp_path, monkeypatch):
    bundles = tmp_path / 'bundles'
    bundles.mkdir()
    protocol = dict(admission={'implementation_test': 'FROZEN_2026_12_04_BEFORE_NEW_TEST_EXECUTION'},
                    folds={'test_years': [2023]}, primary_seed=20261203,
                    seeds=[20261203], qualification='HISTORICAL_REUSE_PSEUDO_OOS')
    path = tmp_path / 'protocol.json'
    path.write_text(json.dumps(protocol))
    calls = []
    def invoke(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=1 if len(calls) == 2 else 0)
    monkeypatch.setattr('subprocess.check_output', lambda *a, **k: 'a' * 40)
    monkeypatch.setattr('subprocess.run', invoke)
    output = tmp_path / 'results'
    first = run_suite(source_root=tmp_path / 'src', bundle_root=bundles, protocol_path=path,
                      runtimes={'fl': 'python'}, output=output, workers=1)
    failed = first['jobs'][1]
    first_log = Path(failed['log'])
    first_log.write_text('original failure')
    second = run_suite(source_root=tmp_path / 'src', bundle_root=bundles, protocol_path=path,
                       runtimes={'fl': 'python'}, output=output, workers=1)
    assert second['jobs'][1]['output'] != failed['output']
    assert second['jobs'][1]['prior_attempts'][0]['status'] == 'FAILED'
    assert first_log.read_text() == 'original failure'
    assert second['jobs'][0]['output'] == first['jobs'][0]['output']
    assert calls[-1][1]['env']['MLFLOW_ALLOW_FILE_STORE'] == 'true'
