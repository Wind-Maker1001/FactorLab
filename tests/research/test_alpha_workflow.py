"""Alpha stage portability and canonical export contracts."""
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd

from factorlab.research import alpha_discovery as alpha_workflow


def test_registered_stage_copies_declared_study_without_rewriting_freeze(tmp_path, monkeypatch):
    source = tmp_path/'study'
    source.mkdir()
    contract = source/'contract.json'
    contract.write_text(json.dumps(dict(code_commit='original-freeze')))
    artifact = source/'targets'/'candidate.parquet'
    artifact.parent.mkdir()
    artifact.write_bytes(b'frozen-targets')
    data = tmp_path/'data'/'qualification_manifest.json'
    data.parent.mkdir()
    data.write_text('{"symbols": []}')
    output = tmp_path/'task'
    seen = []
    monkeypatch.setattr(alpha_workflow, 'screen', lambda args: seen.append(args))
    result = alpha_workflow.execute(dict(stage='screen'),
        dict(study=contract, study_targets=artifact, data=data), output, commit='consumer')
    assert result == dict(entry='alpha_discovery', stage='screen')
    assert seen[0].data == data.parent
    assert seen[0].output == output
    assert (output/'contract.json').read_bytes() == contract.read_bytes()
    assert (output/'targets/candidate.parquet').read_bytes() == b'frozen-targets'
    assert json.loads(contract.read_text())['code_commit'] == 'original-freeze'


def test_export_includes_admission_shape_and_preserves_freeze(tmp_path, monkeypatch):
    index = pd.date_range('2024-01-01', periods=24, freq='h', tz='UTC')
    bars = {'A': pd.DataFrame(np.ones((24, 6)), index=index)}
    funding = {'A': pd.DataFrame(dict(timestamp=index[:1], rate=[0.], mark=[1.]))}
    case = dict(id='execution_stress', fee_multiplier=2, slippage_multiplier=2,
        capacity_multiplier=.5, fill_ratio=.5, delay_bars=1)
    config = dict(windows=dict(test=[index[0].isoformat(), (index[-1]+pd.Timedelta(hours=1)).isoformat()]),
        mechanisms=[dict(id='candidate', control='control')], cost_cases=[case], execution={},
        portfolio=dict(capital_usdt=10000, reserve_trigger=.1, reserve_restore=.2))
    monkeypatch.setattr(alpha_workflow, 'inputs', lambda *a, **kw:
        (dict(config=config, code_commit='original-freeze'), object()))
    monkeypatch.setattr(alpha_workflow, 'prepare_execution_panel', lambda *a:
        (bars, funding, {'A': {}}, [dict(symbol='A', status='CONDITIONAL_EXECUTABLE')]))
    target = pd.DataFrame({'A': [.5]}, index=index[:1])
    monkeypatch.setattr(alpha_workflow.pd, 'read_parquet', lambda *a: target)
    (tmp_path/'test-reveal.json').write_text('{}')
    alpha_workflow.export(SimpleNamespace(output=tmp_path, window='test', case='execution_stress'))
    root = tmp_path/'batch-input-test-execution_stress'
    definition = json.loads((root/'candidate.json').read_text())
    assert definition['data_shape'] == dict(rows=24, assets=1)
    assert definition['code_commit'] == 'original-freeze'
    assert definition['replays'][0]['case'] == case
    with np.load(root/'candidate.npz', allow_pickle=False) as data:
        np.testing.assert_array_equal(data['targets_a'], [[.5]])
    assert json.loads((root/'manifest.json').read_text())['commit'] == 'original-freeze'


def test_freeze_uses_installed_package_sources_without_checkout(tmp_path, monkeypatch):
    from hashlib import sha256
    installed = tmp_path/'site-packages'/'factorlab'
    sources = ["factorlab/research/alpha_discovery.py", "factorlab/research/cross_sectional_data.py"]
    for name in sources:
        path = installed/name.removeprefix('factorlab/')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('# installed source '+name)
    monkeypatch.setattr(alpha_workflow, 'package_files', lambda name: installed)
    config = tmp_path/'config.json'
    config.write_text(json.dumps(dict(data=dict(symbols=[]))))
    data = tmp_path/'data'
    data.mkdir()
    (data/'qualification_manifest.json').write_text('{"symbols": []}')
    output = tmp_path/'output'
    alpha_workflow.freeze(SimpleNamespace(config=config, data=data, output=output,
        terminal_funding=None, commit='installed-commit', source_names=sources))
    contract = json.loads((output/'contract.json').read_text())
    assert contract['code_commit'] == 'installed-commit'
    assert not (output/'tracker').exists()
    assert set(contract['source_identity']) == set(sources)
    for name, identity in contract['source_identity'].items():
        assert identity == sha256((installed/name.removeprefix('factorlab/')).read_bytes()).hexdigest()
    monkeypatch.setattr(alpha_workflow, 'load_public_panel', lambda root: 'loaded')
    assert alpha_workflow.inputs(output)[1] == 'loaded'
    changed = installed/'research/alpha_discovery.py'
    changed.write_text('# changed installed source')
    import pytest
    with pytest.raises(ValueError, match='frozen source changed'):
        alpha_workflow.inputs(output)


def test_test_stage_rejects_lock_for_another_contract(tmp_path, monkeypatch):
    import pytest
    (tmp_path / "contract.json").write_text("{}")
    (tmp_path / "validation-selection-lock.json").write_text(json.dumps(
        dict(contract_sha256="different-contract")))
    monkeypatch.setattr(alpha_workflow, "inputs", lambda *a, **k: ({}, object()))
    with pytest.raises(ValueError, match="selection lock"):
        alpha_workflow.test(SimpleNamespace(output=tmp_path))
