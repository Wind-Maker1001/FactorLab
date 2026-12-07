"""Global discovery keeps receipt authority and explicitly bounded source coverage."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3

import pytest

from factorlab.experiments.research_catalog import Catalog, CatalogError, SUMMARY_BYTES
from factorlab.experiments.tracker import ExperimentTracker, comparison_report_records


@pytest.fixture
def workspace(tmp_path):
    def tracker(name, *, alpha=1, runs=('same',), artifacts=None):
        store = ExperimentTracker(tmp_path / name)
        store.create_experiment('experiment', dict(
            model='ridge', parameters={'alpha': alpha},
            factors=[dict(factor_id='momentum', version='1', definition_hash='factor-hash')],
            dataset={'snapshot': 'pinned'}, label={'name': 'return'},
            windows={'train': None, 'validation': None,
                     'test': ['2024-01-01', '2024-02-01']},
            walk_forward={'mode': 'fixed'}, costs={'commission': 0.001},
        ))
        for run in runs:
            append(store, run, artifacts=artifacts)
        return store

    return tmp_path, tracker


def append(store, identifier, *, artifacts=None):
    return store.append_run(
        'experiment', identifier, code={'commit': None, 'tree': None},
        environment={}, command=['python', '-m', 'factorlab', 'research'],
        status='SUCCEEDED', qualification='SYNTHETIC',
        prediction_metrics={'ic': 0.2}, portfolio_metrics={'return': 0.1},
        artifacts=artifacts, timestamp='2024-02-02T00:00:00+00:00',
        validation={'research_entry': 'momentum-study', 'sample_hash': 'sample',
                    'evaluation': {'benchmark': 'benchmark',
                                   'capital_definition': 'fully-funded'}},
    )


def registry(root, **sources):
    return dict(interface_version=1, roots=[dict(id='root', path=str(root))],
                sources=[dict(id=name, kind='tracker', root='root', path=path)
                         for name, path in sources.items()])


def catalog(root, **sources):
    result = Catalog(root / 'catalog.sqlite', create=True)
    result.configure(registry(root, **sources))
    return result


def test_registry_rejects_escape_and_duplicate_physical_source(workspace):
    root, make_tracker = workspace
    make_tracker('store')
    cat = catalog(root, first='store')
    with pytest.raises(CatalogError) as error:
        cat.configure(registry(root, escaped='../outside'))
    assert error.value.code == 'ROOT_ESCAPE'
    with pytest.raises(CatalogError) as error:
        cat.configure(registry(root, second='store/../store'))
    assert error.value.code == 'DUPLICATE_SOURCE'
    assert [source['id'] for source in cat.status()['sources']] == ['first']


def test_registry_rejects_duplicate_source_ids(workspace):
    root, _ = workspace
    manifest = registry(root, same='store')
    manifest['sources'].append(dict(manifest['sources'][0], path='other'))
    cat = Catalog(root / 'catalog.sqlite', create=True)
    with pytest.raises(CatalogError) as error:
        cat.configure(manifest)
    assert error.value.code == 'INVALID_REGISTRY'
    assert cat.status()['sources'] == []


def test_same_run_ids_remain_distinct_and_resolve_correct_store(workspace):
    root, make_tracker = workspace
    left = make_tracker('left', alpha=1)
    right = make_tracker('right', alpha=2)
    cat = catalog(root, left='left', right='right')
    assert cat.refresh()['complete'] is True
    rows = cat.results()['records']
    assert [(row['reference']['store_id'], row['reference']['run_id'])
            for row in rows] == [('left', 'same'), ('right', 'same')]
    for name, store, alpha in [('left', left, 1), ('right', right, 2)]:
        result = cat.result(name, 'same')
        assert result['evidence']['sha256'] == store.get_run('same')['sha256']
        reproduction = cat.reproduce(name, 'same')
        assert reproduction['executes'] is False
        assert reproduction['reproduction']['definition']['parameters'] == {'alpha': alpha}


def test_results_pages_filters_and_cursor_binding(workspace):
    root, make_tracker = workspace
    make_tracker('left', runs=('a', 'b', 'c'))
    make_tracker('right', alpha=2)
    cat = catalog(root, left='left', right='right')
    cat.refresh()
    filters = {'model': 'ridge', 'status': 'SUCCEEDED', 'qualification': 'SYNTHETIC',
               'entry': 'momentum-study', 'parameter.alpha': 1, 'factor_id': 'momentum',
               'factor.version': '1', 'metric.ic': 0.2}
    first = cat.results(limit=2, filters=filters)
    assert [row['reference']['run_id'] for row in first['records']] == ['a', 'b']
    second = cat.results(limit=2, filters=filters, after=first['next_cursor'])
    assert [row['reference']['run_id'] for row in second['records']] == ['c']
    assert second['next_cursor'] is None
    assert cat.results(filters={'parameter.alpha': 99})['records'] == []
    with pytest.raises(CatalogError) as error:
        cat.results(after=first['next_cursor'], filters={'store_id': 'right'})
    assert error.value.code == 'CURSOR_EXPIRED'
    cat.refresh()
    with pytest.raises(CatalogError) as error:
        cat.results(after=first['next_cursor'], filters=filters)
    assert error.value.code == 'CURSOR_EXPIRED'


def test_refresh_record_and_byte_budgets_continue_without_skipping(workspace):
    root, make_tracker = workspace
    make_tracker('store', runs=('a', 'b', 'c'))
    cat = catalog(root, store='store')
    first = cat.refresh(max_records=2, max_bytes=SUMMARY_BYTES)
    assert first['processed'] == 1
    assert first['summary_bytes'] <= SUMMARY_BYTES
    assert first['sources'][0]['state'] == 'REFRESHING'
    assert first['complete'] is False
    second = cat.refresh(max_records=1)
    assert second['processed'] == 1
    assert second['record_count'] == 2
    last = cat.refresh(max_records=1)
    assert last['processed'] == 1
    assert last['complete'] is True
    assert [row['reference']['run_id'] for row in cat.results()['records']] == ['a', 'b', 'c']


def test_new_lexically_earlier_run_is_discovered_after_completed_cycle(workspace):
    root, make_tracker = workspace
    store = make_tracker('store', runs=('z',))
    cat = catalog(root, store='store')
    cat.refresh()
    append(store, 'a')
    assert cat.results()['coverage'][0]['state'] == 'STALE'
    report = cat.refresh()
    assert report['complete'] is True
    assert report['changed'] == 1
    assert [row['reference']['run_id'] for row in cat.results()['records']] == ['a', 'z']


def test_unavailable_source_preserves_cached_rows_then_recovers(workspace):
    root, make_tracker = workspace
    make_tracker('store')
    cat = catalog(root, store='store')
    cat.refresh()
    (root / 'store').rename(root / 'offline')
    unavailable = cat.refresh()
    assert unavailable['sources'][0]['state'] == 'UNAVAILABLE'
    cached = cat.results()
    assert cached['complete'] is False
    assert cached['records'][0]['reference']['run_id'] == 'same'
    (root / 'offline').rename(root / 'store')
    recovered = cat.refresh()
    assert recovered['complete'] is True
    assert recovered['sources'][0]['error'] is None
    assert recovered['record_count'] == 1


def test_relocation_requires_matching_receipt_anchors(workspace):
    root, make_tracker = workspace
    original = make_tracker('original')
    cat = catalog(root, store='original')
    cat.refresh()
    shutil.copytree(root / 'original', root / 'moved')
    cat.configure(registry(root, store='moved'))
    assert cat.refresh()['complete'] is True
    assert cat.result('store', 'same')['evidence']['sha256'] == original.get_run('same')['sha256']
    make_tracker('conflict', alpha=2)
    with pytest.raises(CatalogError) as error:
        cat.configure(registry(root, store='conflict'))
    assert error.value.code == 'MIGRATION_CONFLICT'
    assert Path(cat.status()['sources'][0]['path']) == root / 'moved'


def test_stale_tracker_index_is_not_used_as_receipt_authority(workspace):
    root, make_tracker = workspace
    store = make_tracker('store')
    other = make_tracker('other', alpha=2)
    replacement = other.get_run('same')
    with sqlite3.connect(store.root / 'index.sqlite3') as db:
        db.execute("UPDATE records SET payload=? WHERE kind='runs' AND id='same'",
                   (json.dumps(replacement),))
    cat = catalog(root, store='store')
    report = cat.refresh()
    assert report['sources'][0]['state'] == 'CORRUPT'
    assert json.loads(report['sources'][0]['error'])['code'] == 'SOURCE_INDEX_STALE'
    assert report['record_count'] == 0
    store.rebuild_index()
    assert cat.refresh()['complete'] is True


def test_discovery_does_not_open_large_artifacts_or_results_receipts(workspace, monkeypatch):
    root, make_tracker = workspace
    artifact = root / 'large.bin'
    artifact.write_bytes(b'x' * (SUMMARY_BYTES + 1))
    store = make_tracker('store', artifacts={'predictions': {'path': str(artifact)}})
    cat = catalog(root, store='store')
    original_open = Path.open

    def no_large_artifact(path, *args, **kwargs):
        assert path != artifact, 'Discovery must not read large referenced artifacts'
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', no_large_artifact)
    assert cat.refresh()['complete'] is True

    def catalog_reads_only(path, *args, **kwargs):
        assert not path.is_relative_to(store.root), 'Results must use cached summaries'
        return no_large_artifact(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', catalog_reads_only)
    row, = cat.results()['records']
    assert row['summary']['artifacts']['predictions']['path'] == str(artifact)


def test_reuse_missing_provenance_is_unprovable_and_parameters_differ(workspace):
    root, make_tracker = workspace
    make_tracker('left')
    make_tracker('equal')
    make_tracker('different', alpha=2)
    cat = catalog(root, left='left', equal='equal', different='different')
    cat.refresh()
    left = dict(store_id='left', run_id='same')
    report = cat.reuse([left, dict(store_id='equal', run_id='same')])
    assert report['outcome'] == 'UNPROVABLE'
    assert report['automatic_reuse'] is False
    assert {'code.commit', 'code.tree', 'dataset.inputs'} <= {
        gap['field'] for gap in report['evidence_gaps']}
    report = cat.reuse([left, dict(store_id='different', run_id='same')])
    assert report['outcome'] == 'NOT_IDENTICAL'
    assert any(item['field'] == '/definition/parameters/alpha'
               for item in report['differences'])


def test_compare_matches_shared_helper_with_global_references(workspace):
    root, make_tracker = workspace
    left = make_tracker('left')
    right = make_tracker('right', alpha=2)
    cat = catalog(root, left='left', right='right')
    cat.refresh()
    refs = [dict(store_id='right', run_id='same'), dict(store_id='left', run_id='same')]
    expected = comparison_report_records([
        (ref, store.get_run('same'), store.get_experiment('experiment')['payload'])
        for ref, store in zip(refs, [right, left])
    ])
    expected['interface_version'] = 1
    assert cat.compare(refs) == expected
    assert [row['run_id'] for row in expected['rows']] == refs


def test_complete_reuse_evidence_verifies_outputs_and_detects_mutation(workspace):
    root, make_tracker = workspace
    output = root / 'output.json'
    output.write_bytes(b'{"prediction":0.25}')
    artifacts = {'predictions': {'path': str(output),
                               'sha256': sha256(output.read_bytes()).hexdigest()}}
    for name in ('left', 'right'):
        store = make_tracker(name, runs=())
        definition = store.get_experiment('experiment')['payload']
        definition['dataset']['inputs'] = {
            'prices': {'sha256': sha256(b'pinned prices').hexdigest()}}
        store.create_experiment('complete', definition)
        store.append_run(
            'complete', 'same', code={'commit': 'a' * 40, 'tree': 'b' * 40,
                                      'dirty': False},
            environment={'python': '3.14.0', 'device': 'cpu',
                         'dependencies': {'numpy': '2.3.0'}},
            command=['python', '-m', 'factorlab', 'research'],
            status='SUCCEEDED', qualification='SYNTHETIC', artifacts=artifacts,
            validation={'randomness_identity': {'seed': 42, 'generator': 'PCG64'},
                        'sample_hash': 'sample',
                        'evaluation': {'benchmark': 'market', 'capital_definition': 'funded'},
                        'execution_identity': {
                            'code': {'commit': 'a' * 40, 'tree': 'b' * 40, 'dirty': False},
                            'command': ['python', '-m', 'factorlab', 'research']}},
            timestamp='2024-02-02T00:00:00+00:00',
        )
    cat = catalog(root, left='left', right='right')
    assert cat.refresh()['complete'] is True
    refs = [dict(store_id=name, run_id='same') for name in ('left', 'right')]
    proven = cat.reuse(refs)
    assert proven['outcome'] == 'PROVEN_IDENTICAL'
    assert proven['differences'] == proven['evidence_gaps'] == []
    assert proven['automatic_reuse'] is False
    output.write_bytes(b'{"prediction":0.75}')
    mutated = cat.reuse(refs)
    assert mutated['outcome'] == 'UNPROVABLE'
    assert mutated['differences'] == []
    assert {(gap['reference']['store_id'], gap['code'], gap['field'])
            for gap in mutated['evidence_gaps']} == {
                (name, 'OUTPUT_INTEGRITY_MISMATCH', 'artifacts.predictions')
                for name in ('left', 'right')}


def test_failed_source_refresh_does_not_publish_partial_entries(workspace):
    root, make_tracker = workspace
    store = make_tracker('store', runs=('a',))
    cat = catalog(root, store='store')
    cat.refresh()
    original = cat.results()['records']
    append(store, 'b')
    append(store, 'c')
    other = make_tracker('other', alpha=2, runs=('c',))
    with sqlite3.connect(store.root / 'index.sqlite3') as db:
        db.execute("UPDATE records SET payload=? WHERE kind='runs' AND id='c'",
                   (json.dumps(other.get_run('c')),))
    failed = cat.refresh()
    assert failed['sources'][0]['state'] == 'CORRUPT'
    assert failed['changed'] == 0
    assert cat.results()['records'] == original
    store.rebuild_index()
    recovered = cat.refresh()
    assert recovered['complete'] is True
    assert recovered['changed'] == 2
    assert [row['reference']['run_id'] for row in cat.results()['records']] == ['a', 'b', 'c']


def test_single_record_budget_advances_all_sources_without_starvation(workspace):
    root, make_tracker = workspace
    make_tracker('first', runs=('a', 'b'))
    make_tracker('second', runs=('a', 'b'))
    cat = catalog(root, first='first', second='second')
    reports = [cat.refresh(max_records=1) for _ in range(4)]
    assert [report['processed'] for report in reports] == [1, 1, 1, 1]
    assert [report['record_count'] for report in reports] == [1, 2, 3, 4]
    assert reports[-1]['complete'] is True
    assert [(row['reference']['store_id'], row['reference']['run_id'])
            for row in cat.results()['records']] == [
                ('first', 'a'), ('first', 'b'), ('second', 'a'), ('second', 'b')]


@pytest.mark.parametrize('initial', ['missing', 'oversized', 'absent-study', 'oversized-study'])
def test_refresh_revisits_known_summary_dependencies(workspace, initial):
    root, make_tracker = workspace
    store = make_tracker('store', runs=())
    directory = root / 'financial'
    directory.mkdir()
    report = directory / 'report.json'
    study = directory / 'study.json'
    if initial in {'absent-study', 'oversized-study'}:
        report.write_text('{"status":"SUCCEEDED"}')
    elif initial == 'oversized':
        report.write_text(' ' * (SUMMARY_BYTES + 1))
    if initial == 'oversized-study':
        study.write_text(' ' * (SUMMARY_BYTES + 1))
    store.append_run(
        'experiment', 'same', code={'commit': None, 'tree': None},
        environment={}, command=[], status='SUCCEEDED', qualification='SYNTHETIC',
        validation={'research_entry': 'cross_strategy',
                    'financial_result_reference': 'report.json',
                    'results_directory': str(directory)},
    )
    cat = catalog(root, store='store')
    assert cat.refresh()['complete'] is True
    before, = cat.results()['records']
    observed = {state['path']: state for state in before['evidence']['observed_files']}
    assert str(report) in observed
    assert str(study) in observed
    if initial == 'missing':
        assert observed[str(report)]['missing'] is True
    if initial == 'absent-study':
        assert observed[str(study)]['missing'] is True
    report.write_text('{"status":"SUCCEEDED","net_return":0.25}')
    study.write_text('{"status":"SUCCEEDED","final_nav":125}')
    updated = cat.refresh()
    assert updated['complete'] is True
    assert updated['changed'] == 1
    after, = cat.results()['records']
    financial = after['summary']['financial_results']
    assert financial['status'] == financial['study']['status'] == 'READ'
    assert financial['summary']['net_return'] == 0.25
    assert financial['study']['summary']['final_nav'] == 125


@pytest.mark.parametrize('outcome,expected', [(None, None), ('execution failed', 'execution failed'),
                                            ({'error': 'worker failed'}, 'worker failed')])
def test_validation_outcome_accepts_null_string_and_object(workspace, outcome, expected):
    root, make_tracker = workspace
    store = make_tracker('store', runs=())
    store.append_run('experiment', 'same', code={'commit': None, 'tree': None},
                     environment={}, command=[], status='FAILED',
                     validation={'outcome': outcome})
    cat = catalog(root, store='store')
    assert cat.refresh()['complete'] is True
    row, = cat.results()['records']
    assert row['summary']['failure_reason'] == expected
