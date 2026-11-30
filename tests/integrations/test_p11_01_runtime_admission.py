"""The scoped P11 transition must not admit unrelated source or identity changes."""
from contextlib import nullcontext
from copy import deepcopy
import json
import sqlite3
from types import SimpleNamespace

import pytest

from tools import migrate_p11_01_runtime as migration
from tools.migrate_p11_01_runtime import (COMPUTE_CHANGES, PACKAGES, TRANSITION_FILE,
                                         qualify)

TRANSITION = json.loads(TRANSITION_FILE.read_text())
PAIRS = TRANSITION['source_pairs']


@pytest.mark.parametrize('manifest_path,replacement_revision', [
    (migration.TRANSITION_FILE, 'a90e00dec582966804c53104694b744008850c59'),
    (migration.REVIEW_FIX_TRANSITION_FILE, '97d029a419105203141c6b3a385ff03f28ae52ff'),
    (migration.RUNTIME_STABILITY_TRANSITION_FILE, 'da3820233d9cd9fb90f4aacdaee2a9babd2a29b7'),
])
def test_p11_transitions_bind_historical_source_endpoints(manifest_path, replacement_revision):
    import ast
    import hashlib
    from pathlib import Path
    import subprocess
    from factorlab.strategies.runtime_migration import _PROBE

    transition = json.loads(manifest_path.read_text())
    root = Path(__file__).resolve().parents[2]
    node = next(node for node in ast.parse(_PROBE).body
        if isinstance(node, ast.FunctionDef) and node.name == 'ast_identity')
    namespace = dict(ast=ast, json=json, sha256=hashlib.sha256)
    exec(compile(ast.Module(body=[node], type_ignores=[]), '<identity>', 'exec'), namespace)
    for name, pair in transition['source_pairs'].items():
        path = 'src/' + name.replace('.', '/') + '.py'
        for side, revision in [('previous', transition['qualification']['previous_revision']),
                               ('replacement', replacement_revision)]:
            result = subprocess.run(['git', 'show', revision + ':' + path], cwd=root,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if pair[side] is None:
                assert result.returncode != 0
            else:
                assert result.returncode == 0, result.stderr.decode()
                assert namespace['ast_identity'](ast.parse(result.stdout)) == pair[side], (name, side)


@pytest.fixture
def probes():
    manifest = dict(package_id=PACKAGES['V69_CAUSAL'])
    previous = dict(manifest=manifest, binding=dict(package_id=manifest['package_id'],
        runtime_sha256='original'), sources={name: pair['previous'] for name,pair in PAIRS.items()
                                           if pair['previous'] is not None},
        dependencies={'numpy':'original'},interpreter={'stdlib':'original'})
    replacement = deepcopy(previous)
    replacement['binding']['runtime_sha256']='candidate'
    replacement['sources']={name:pair['replacement'] for name,pair in PAIRS.items()}
    return previous,replacement,manifest


def admit(probes, old_closure=COMPUTE_CHANGES, new_closure=COMPUTE_CHANGES):
    return qualify(*probes, old_closure, new_closure, TRANSITION)


def test_exact_transition_preserves_probe_inputs(probes):
    retained=deepcopy(probes)
    receipt=admit(probes)
    assert receipt['kind']=='P11_01_QUALIFIED_EXECUTOR_TRANSITION'
    assert probes==retained


@pytest.mark.parametrize('side',[0,1])
@pytest.mark.parametrize('name',sorted(PAIRS))
def test_any_unreviewed_source_endpoint_is_rejected(probes,side,name):
    probes[side]['sources'][name]='unreviewed'
    with pytest.raises(ValueError,match='source pair'):
        admit(probes)


@pytest.mark.parametrize('key',['sources','binding','manifest','dependencies','interpreter'])
def test_unlisted_changes_remain_under_normal_compatibility_gate(probes,key):
    probes[1][key]['unrelated']='changed'
    with pytest.raises(ValueError):
        admit(probes)


@pytest.mark.parametrize('side',[0,1])
def test_host_exception_imported_into_compute_is_rejected(probes,side):
    closures=[set(COMPUTE_CHANGES),set(COMPUTE_CHANGES)]
    closures[side].add('factorlab.trading.capital')
    with pytest.raises(ValueError,match='compute closure'):
        admit(probes,*closures)


def test_package_scope_and_reverse_direction_are_rejected(probes):
    bad=deepcopy(probes)
    bad[2]['package_id']='another-package'
    with pytest.raises(ValueError,match='qualified Alpaca package'):
        admit(bad)
    with pytest.raises(ValueError,match='source pair'):
        admit((probes[1],probes[0],probes[2]))


@pytest.mark.parametrize('failure',['last_probe','cash_policy','population','frozen_input'])
def test_rejection_precedes_every_admission(tmp_path,monkeypatch,probes,failure):
    admissions=[]
    closed=[]
    population=dict(PACKAGES)
    if failure=='population':
        population.pop('V69_CAUSAL')
    with sqlite3.connect(tmp_path/'portfolio.sqlite3') as db:
        db.execute('CREATE TABLE portfolio_risk_config(payload TEXT)')
        policy={'V69_CAUSAL':{}} if failure=='cash_policy' else {}
        db.execute('INSERT INTO portfolio_risk_config VALUES(?)',
                   (json.dumps({'limits':{'equity_margin':policy}}),))

    class View:
        def __init__(self,owner):
            self.instance_id=owner
        def pending(self):
            return None
        def activation_callback(self):
            return None
        def manifest(self,package):
            return {'package_id':package}
        def admit_runtime_upgrade(self,*args):
            admissions.append(self.instance_id)
        def close(self):
            closed.append(self.instance_id)

    class Registry:
        db=SimpleNamespace(execute=lambda _:population.items())
        def for_instance(self,owner):
            return View(owner)
        def close(self):
            pass

    calls=0
    def probe(python,package):
        nonlocal calls
        calls+=1
        if failure=='last_probe' and calls==6:
            raise ValueError('unreviewed last instance')
        result=deepcopy(probes[(calls-1)%2])
        result['manifest']['package_id']=package.name
        result['binding']['package_id']=package.name
        return result,set(COMPUTE_CHANGES)

    def drained(*args):
        if failure=='frozen_input':
            raise ValueError('uncommitted frozen input')

    monkeypatch.setattr(migration,'private_root',lambda root:root)
    monkeypatch.setattr(migration,'owner_lock',lambda _:nullcontext())
    monkeypatch.setattr(migration,'DeploymentStore',lambda _:Registry())
    monkeypatch.setattr(migration,'probe',probe)
    monkeypatch.setattr(migration,'_events',lambda *args:())
    monkeypatch.setattr(migration,'require_drained',drained)
    with pytest.raises(ValueError):
        migration.migrate(tmp_path,'previous-python')
    assert admissions==[]
    if failure=='last_probe':
        assert len(closed)==3
