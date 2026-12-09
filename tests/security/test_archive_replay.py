"""Historical replay prerequisites and targeted original-body execution."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def replay(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('archive_replay', ROOT / 'tools/security/archive_replay.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    candidate = tmp_path / 'candidate'
    candidate.mkdir()
    source = tmp_path / 'synthetic-upstream'
    source.mkdir()
    subprocess.run(['git', 'init', str(source)], check=True, capture_output=True)
    monkeypatch.setattr(module, 'ROOT', candidate)
    return module, candidate, source


def test_missing_original_commit_is_not_success(replay, monkeypatch):
    module, candidate, source = replay
    output = candidate / 'missing-evidence'
    monkeypatch.setattr(sys, 'argv', ['archive_replay', '--source', str(source),
                        '--output', str(output), '--tests', 'tests/research/test_c01_preservation.py'])
    assert module.main() == 2
    receipt = json.loads((output / 'receipt.json').read_bytes())
    assert receipt['status'] == 'NOT_RUN'
    assert receipt['reason'] == 'ORIGINAL_SOURCE_COMMIT_UNAVAILABLE'
    assert receipt['source_commit'] == module.SOURCE_COMMIT
    assert receipt['approval'] == 'BLOCKED'
    assert receipt['financial_admission'] is False
    assert not (output / 'snapshot').exists()


@pytest.mark.parametrize('body,code,status,selector', [
    ('assert 2 + 2 == 4', 0, 'PASS', 'original'),
    ('assert False, "original refusal remains visible"', 1, 'FAIL', 'original'),
    ('assert True', None, None, 'absolute'),
    ('assert True', None, None, 'parent'),
    ('assert True', None, None, 'untracked'),
    ('assert True', None, None, 'option'),
])
def test_named_archive_nodes_run_original_bodies_without_full_replay(replay, monkeypatch, body, code, status, selector):
    module, candidate, source = replay
    tests = source / 'tests'
    tests.mkdir()
    (tests / 'test_control.py').write_text('def test_control():\n    ' + body + '\n', encoding='utf-8')
    (tests / 'test_unselected.py').write_text('raise RuntimeError("outside requested historical scope")\n', encoding='utf-8')
    for args in (['add', '.'], ['-c', 'user.name=Synthetic archive fixture',
                 '-c', 'user.email=fixture@example.invalid', 'commit', '-m', 'Synthetic test input']):
        subprocess.run(['git', '-C', str(source), *args], check=True, capture_output=True)
    commit = subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip()
    monkeypatch.setattr(module, 'SOURCE_COMMIT', commit)
    output = candidate / 'named-replay'
    external = candidate / 'test_external.py'
    external.write_text('def test_external():\n    pass\n', encoding='utf-8')
    selected = {'original': 'tests/test_control.py::test_control',
                'absolute': str(source / 'tests/test_control.py'),
                'parent': '../../test_external.py',
                'untracked': 'tests/not_tracked.py', 'option': '--help'}[selector]
    monkeypatch.setattr(sys, 'argv', ['archive_replay', '--source', str(source),
                        '--output', str(output), '--tests=' + selected])
    if selector != 'original':
        with pytest.raises(ValueError, match='tracked file inside the pinned archive'):
            module.main()
        assert not (output / 'receipt.json').exists()
        return
    assert module.main() == code
    receipt = json.loads((output / 'receipt.json').read_bytes())
    assert receipt['selected_tests'] == ['tests/test_control.py::test_control']
    assert receipt['status'] == status
    assert receipt['snapshot_changed_files'] == []
    assert receipt['source_unchanged'] is True
    assert receipt['approval'] == 'BLOCKED'
    assert receipt['financial_admission'] is False
    assert sum(int(s['tests']) for s in receipt['junit_suites']) == 1
