"""Reuse proof requires executed identities and bounded matching outputs."""
from copy import deepcopy
from hashlib import sha256

import pytest

from factorlab.experiments.research_catalog import Catalog, SUMMARY_BYTES


@pytest.fixture
def pair(tmp_path):
    refs = [dict(store_id='left', run_id='run'), dict(store_id='right', run_id='run')]
    code = dict(commit='a' * 40, tree='b' * 40, dirty=False)
    command = ['python', 'research.py', '--seed', '1']
    definition = dict(model='ridge', parameters={}, factors=[],
                      dataset={'inputs': {'data': {'sha256': 'c' * 64}}},
                      windows={}, label={}, costs={}, walk_forward={'mode': 'fixed'})
    records = []
    for index in range(2):
        path = tmp_path / str(index)
        path.write_bytes(b'output')
        run = dict(status='SUCCEEDED', qualification='SYNTHETIC', code=deepcopy(code), command=list(command),
                   environment=dict(dependencies={'numpy': '2.0'}, python='3.12', device='cpu'),
                   validation=dict(sample_hash='sample',
                                   evaluation={'benchmark': 'market', 'capital_definition': 'funded'},
                                   randomness_identity={'seed': 1},
                                   execution_identity=dict(code=deepcopy(code), command=list(command))),
                   artifacts={'result': {'path': str(path), 'sha256': sha256(b'output').hexdigest()}})
        records.append((None, {'payload': {'run': run}}, {'payload': deepcopy(definition)}))
    catalog = object.__new__(Catalog)
    catalog._resolve = lambda store_id, run_id: records[0 if store_id == 'left' else 1]
    return catalog, refs, records


def test_runner_unsupported_retains_all_evidence_gaps_with_differences(pair):
    catalog, refs, records = pair
    for _, record, _ in records:
        run = record['payload']['run']
        run['validation']['strict_reuse'] = dict(supported=False)
        run['validation'].pop('randomness_identity')
        run['validation'].pop('execution_identity')
        run['code']['tree'] = None
        run['code'].pop('dirty')
        run['environment'].pop('dependencies')
    records[1][1]['payload']['run']['command'].append('--different')
    result = catalog.reuse(refs)
    assert result['outcome'] == 'NOT_IDENTICAL'
    for ref in refs:
        gaps = {gap['field']: gap['code'] for gap in result['evidence_gaps']
                if gap['reference'] == ref}
        assert gaps['validation.strict_reuse'] == 'RUNNER_STRICT_REUSE_UNSUPPORTED'
        assert {'code.tree', 'code.clean', 'environment.dependencies', 'randomness',
                'validation.execution_identity'} <= gaps.keys()


def test_complete_matching_proof(pair):
    catalog, refs, _ = pair
    result = catalog.reuse(refs)
    assert result['outcome'] == 'PROVEN_IDENTICAL'
    assert result['verification_bytes'] == 12


@pytest.mark.parametrize('change', ['command', 'output', 'output_set'])
def test_different_executions_or_outputs_are_not_identical(pair, change):
    catalog, refs, records = pair
    run = records[1][1]['payload']['run']
    if change == 'command':
        run['command'].append('--other')
        run['validation']['execution_identity']['command'] = list(run['command'])
    elif change == 'output_set':
        run['artifacts']['renamed'] = run['artifacts'].pop('result')
    else:
        from pathlib import Path
        Path(run['artifacts']['result']['path']).write_bytes(b'different')
        run['artifacts']['result']['sha256'] = sha256(b'different').hexdigest()
    assert catalog.reuse(refs)['outcome'] == 'NOT_IDENTICAL'


@pytest.mark.parametrize('change', ['execution', 'dirty', 'input_hash', 'output_hash', 'directory', 'size'])
def test_incomplete_proofs_are_unprovable(pair, tmp_path, change):
    catalog, refs, records = pair
    for _, record, definition in records:
        run = record['payload']['run']
        if change == 'execution':
            run['validation'].pop('execution_identity')
        elif change == 'dirty':
            run['code'].pop('dirty')
        elif change == 'input_hash':
            definition['payload']['dataset']['inputs']['data']['sha256'] = 'not-a-digest'
        elif change == 'output_hash':
            run['artifacts']['result']['sha256'] = 'not-a-digest'
        elif change == 'directory':
            run['artifacts']['result']['path'] = str(tmp_path)
        else:
            run['artifacts']['result']['size'] = 999
    assert catalog.reuse(refs)['outcome'] == 'UNPROVABLE'


def test_verified_compact_summary_does_not_upgrade_large_detail(pair):
    import json
    from pathlib import Path
    from factorlab.experiments.lifecycle import artifact_receipt
    from factorlab.experiments.research_records import _write_financial_summary
    from factorlab.experiments.research_discovery import _financial_summary

    catalog, refs, records = pair
    for _, record, _ in records:
        run = record['payload']['run']
        directory = Path(run['artifacts']['result']['path']).with_suffix('.results')
        directory.mkdir()
        report = directory / 'report.json'
        report.write_text(json.dumps(dict(status='COMPLETED', metrics={'return': .1},
                                         observations=['x' * SUMMARY_BYTES])), encoding='utf-8')
        run['artifacts'] = {'report.json': artifact_receipt(report)}
        summary = _write_financial_summary(directory, run['artifacts'])
        run['artifacts'][summary.name] = artifact_receipt(summary)
        run['validation'].update(results_directory=str(directory),
            financial_result_reference='report.json', financial_summary_reference=summary.name,
            strict_reuse=dict(supported=False))
        assert _financial_summary(run)['status'] == 'VERIFIED_SUMMARY'
    result = catalog.reuse(refs)
    assert result['outcome'] == 'UNPROVABLE'
    assert result['verification_bytes'] <= SUMMARY_BYTES
    for ref in refs:
        codes = {gap['code'] for gap in result['evidence_gaps'] if gap['reference'] == ref}
        assert 'OUTPUT_EXCEEDS_VERIFICATION_BUDGET' in codes
        assert 'RUNNER_STRICT_REUSE_UNSUPPORTED' in codes


def test_detail_tamper_is_not_hidden_by_verified_summary(pair):
    import json
    from pathlib import Path
    from factorlab.experiments.lifecycle import artifact_receipt
    from factorlab.experiments.research_records import _write_financial_summary
    from factorlab.experiments.research_discovery import _financial_summary

    catalog, refs, records = pair
    for _, record, _ in records:
        run = record['payload']['run']
        directory = Path(run['artifacts']['result']['path']).with_suffix('.results')
        directory.mkdir()
        report = directory / 'report.json'
        report.write_text(json.dumps(dict(status='COMPLETED', net_return=.1)), encoding='utf-8')
        run['artifacts'] = {'report.json': artifact_receipt(report)}
        summary = _write_financial_summary(directory, run['artifacts'])
        run['artifacts'][summary.name] = artifact_receipt(summary)
        run['validation'].update(results_directory=str(directory),
            financial_summary_reference=summary.name)
        report.write_bytes(report.read_bytes().replace(b'0.1', b'0.9'))
        assert _financial_summary(run)['detail_verification'] == 'NOT_VERIFIED'
    result = catalog.reuse(refs)
    assert result['outcome'] == 'UNPROVABLE'
    assert sum(gap['code'] == 'OUTPUT_INTEGRITY_MISMATCH'
               for gap in result['evidence_gaps']) == 2


def test_output_budget_is_total_across_both_references(pair):
    from pathlib import Path
    catalog, refs, records = pair
    content = b'x' * (SUMMARY_BYTES // 2 + 1)
    for _, record, _ in records:
        artifact = record['payload']['run']['artifacts']['result']
        Path(artifact['path']).write_bytes(content)
        artifact['sha256'] = sha256(content).hexdigest()
    result = catalog.reuse(refs)
    assert result['outcome'] == 'UNPROVABLE'
    assert result['verification_bytes'] == len(content)
    assert any(gap['code'] == 'OUTPUT_EXCEEDS_VERIFICATION_BUDGET'
               for gap in result['evidence_gaps'])


@pytest.mark.parametrize('field', ['sample_hash', 'evaluation', 'qualification', 'benchmark', 'capital_definition'])
def test_missing_comparison_evidence_is_unprovable(pair, field):
    catalog, refs, records = pair
    for _, record, _ in records:
        run = record['payload']['run']
        if field == 'qualification':
            run['qualification'] = 'UNKNOWN'
        elif field in ('benchmark', 'capital_definition'):
            run['validation']['evaluation'].pop(field)
        else:
            run['validation'].pop(field)
    assert catalog.reuse(refs)['outcome'] == 'UNPROVABLE'


@pytest.mark.parametrize('field', ['sample_hash', 'benchmark', 'capital_definition'])
def test_different_comparison_evidence_is_not_identical(pair, field):
    catalog, refs, records = pair
    validation = records[1][1]['payload']['run']['validation']
    if field == 'sample_hash':
        validation[field] = 'other'
    else:
        validation['evaluation'][field] = 'other'
    assert catalog.reuse(refs)['outcome'] == 'NOT_IDENTICAL'


def test_prediction_only_evidence_needs_no_financial_identity(pair):
    catalog, refs, records = pair
    for _, record, definition in records:
        definition['payload']['costs'] = {'mode': 'NOT_APPLICABLE_PREDICTION'}
        record['payload']['run']['validation']['evaluation'] = {'mode': 'prediction'}
    assert catalog.reuse(refs)['outcome'] == 'PROVEN_IDENTICAL'


def test_nonregular_output_is_opened_nonblocking(pair, monkeypatch):
    import os
    import stat
    from types import SimpleNamespace
    catalog, refs, _ = pair
    original = os.open
    flags_seen = []

    def open_output(path, flags):
        flags_seen.append(flags)
        return original(path, flags)

    monkeypatch.setattr(os, 'open', open_output)
    monkeypatch.setattr(os, 'fstat', lambda _: SimpleNamespace(st_mode=stat.S_IFIFO, st_size=0))
    result = catalog.reuse(refs)
    assert result['outcome'] == 'UNPROVABLE'
    assert all(flags & os.O_NONBLOCK for flags in flags_seen) if hasattr(os, 'O_NONBLOCK') else flags_seen
    assert all(gap['code'] == 'OUTPUT_NOT_REGULAR_FILE' for gap in result['evidence_gaps'])
