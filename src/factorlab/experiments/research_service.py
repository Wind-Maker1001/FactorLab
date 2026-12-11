"""Shared read-only research discovery and resource planning orchestration."""
import json
from pathlib import Path

from .research_discovery import result_summary, validate_report
from .research_tasks import load_manifest
from .workload_registry import workload_scope


def status(source):
    return json.loads((Path(source) / 'state.json').read_text(encoding='utf-8'))


class MissingTrackerIndex(ValueError):
    """The requested store has no existing query index."""


def _tracker(path):
    from .tracker import ExperimentTracker
    path = Path(path)
    if not (path / 'index.sqlite3').is_file():
        raise MissingTrackerIndex('Tracker index is absent: select an existing indexed store')
    return ExperimentTracker(path, readonly=True)


def _limit(limit):
    if not 1 <= limit <= 1000:
        raise ValueError('--limit must lie in [1, 1000]')


def results(tracker_path, *, limit=50, after=None, model=None, status=None, qualification=None):
    _limit(limit)
    tracker = _tracker(tracker_path)
    page = tracker.query_page(limit=limit, after=after, model=model, status=status,
                              qualification=qualification)
    return dict(interface_version=1, next_cursor=page['next_cursor'],
                records=[result_summary(tracker, record['id'], record=record)
                         for record in page['records']])


def result(tracker_path, run_id):
    return result_summary(_tracker(tracker_path), run_id)


def reproduce(tracker_path, run_id):
    return _tracker(tracker_path).reproduction(run_id)


def compare(tracker_path, run_ids):
    if not 2 <= len(run_ids) <= 100 or len(set(run_ids)) != len(run_ids):
        raise ValueError('compare requires 2 to 100 distinct --run-id values')
    return _tracker(tracker_path).comparison_report(run_ids)


def _catalog(path, *, create=False):
    from .research_catalog import Catalog
    return Catalog(path, create=create)


def catalog_configure(path, manifest):
    return _catalog(path, create=True).configure(manifest)


def catalog_refresh(path, *, max_records=1000, max_bytes=8388608, rebuild=False):
    return _catalog(path).refresh(max_records=max_records, max_bytes=max_bytes, rebuild=rebuild)


def catalog_status(path):
    return _catalog(path).status()


def catalog_results(path, *, limit=50, after=None, filters=None):
    return _catalog(path).results(limit=limit, after=after, filters=filters)


def catalog_result(path, store_id, run_id):
    return _catalog(path).result(store_id, run_id)


def catalog_reproduce(path, store_id, run_id):
    return _catalog(path).reproduce(store_id, run_id)


def catalog_compare(path, refs):
    return _catalog(path).compare(refs)


def catalog_reuse(path, refs):
    return _catalog(path).reuse(refs)


def data(*, inventory=None, version_store=None, catalog=None, version=None, limit=50, offset=0,
         source=None, data_type=None):
    from .research_data_discovery import inventory_assets, version_assets
    if sum(value is not None for value in (inventory, version_store, catalog)) != 1:
        raise ValueError('select exactly one --inventory CSV, --version-store ROOT or --catalog INDEX')
    if not 1 <= limit <= 1000 or offset < 0:
        raise ValueError('--limit must lie in [1, 1000] and --offset must be nonnegative')
    if version is not None and version_store is None:
        raise ValueError('--data-version requires --version-store')
    options = dict(limit=limit, offset=offset, source=source, data_type=data_type)
    if catalog is not None:
        from .research_data_catalog import AssetCatalog
        return AssetCatalog(catalog, readonly=True).query(**options)
    return (inventory_assets(inventory, **options) if inventory is not None else
            version_assets(version_store, version=version, **options))


def match(requirements, **data_options):
    from .research_data_discovery import match_assets, match_catalog, _validate_requirement
    if isinstance(requirements, (str, Path)):
        requirements = json.loads(Path(requirements).read_text(encoding='utf-8'))
    if data_options.get('catalog') is not None:
        _validate_requirement(requirements)
        from .research_data_catalog import AssetCatalog
        if any(data_options.get(key) is not None for key in ('inventory', 'version_store', 'version')):
            raise ValueError('catalog matching cannot select an inventory or version store')
        catalog = AssetCatalog(data_options['catalog'], readonly=True)
        assets = catalog.iter_assets(source=data_options.get('source') or requirements.get('source'),
                                     data_type=data_options.get('data_type') or requirements.get('data_type'),
                                     market=requirements.get('market'))
        report = match_catalog(assets, requirements, limit=data_options.get('limit', 50),
                               offset=data_options.get('offset', 0))
        report['roots'] = catalog.roots()
        return report
    page = data(**data_options)
    report = match_assets(page['assets'], requirements)
    report.update(next_offset=page['next_offset'], candidate_scope='SELECTED_PAGE')
    return report


@workload_scope()
def plan(manifest_path, *, cloud=None, json_output=True):
    from .research_selection import probe_resources, select_task, ResourceRefusal
    from .research_workloads import admission_task
    manifest_path = Path(manifest_path)
    if json_output:
        report = validate_report(manifest_path)
        if not report['valid']:
            return report
        manifest = report['manifest']
    else:
        manifest = load_manifest(manifest_path)
    selections = []
    for index, task in enumerate(manifest['tasks']):
        normalized = admission_task(task, manifest_path.resolve().parent)
        try:
            selection = select_task(normalized, probe_resources(task['device'] != 'cpu'), cloud)
        except ResourceRefusal as error:
            if not json_output:
                raise
            selections.append(dict(id=task['id'], state='REFUSED', diagnostics=[dict(
                code='RESOURCE_REFUSED', path='/tasks/' + str(index), message=str(error),
                context={key: task[key] for key in ('device', 'memory_budget_mb',
                                                   'gpu_memory_limit_mb', 'timeout_seconds')})]))
        else:
            item = dict(id=task['id'], selection=selection)
            if json_output:
                item['state'] = 'PLANNED'
            selections.append(item)
    return (dict(interface_version=1, valid=True, runnable=all(
                     item['state'] == 'PLANNED' for item in selections),
                 task_count=len(selections), tasks=selections,
                 reproduction_command=['factorlab-research', 'local', '--manifest', str(manifest_path.resolve()),
                                       '--output', 'NEW_RUN_DIRECTORY'])
            if json_output else selections)
