"""Private, explicit-root P23-04 acceptance against an installed FactorLab wheel.

Run outside the source tree with ``python -I /path/to/this_script --help``.
Registrations JSON is a list of AssetCatalog.register keyword mappings. Match
JSON contains one requirement mapping. Supply JSON contains plan_supply keyword
arguments (root, requirements, source and optional version). No acquisition is
performed: only a proven no-op plan may be executed. An optional changed-roots
JSON registers a separately published child version before the changed refresh.
All output, including absolute asset locators, is private evidence.
"""
import argparse
import copy
import importlib.resources
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import perf_counter

import psutil


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def peak_memory():
    info = psutil.Process().memory_info()
    # Windows exposes the process high-water mark, not just a point RSS sample.
    for name in ('peak_wset', 'peak_rss'):
        if hasattr(info, name):
            return dict(rss_bytes=info.rss, peak_rss_bytes=getattr(info, name),
                        peak_source='psutil.memory_info.' + name,
                        scope='harness_process_lifetime_excludes_worker_processes')
    raise RuntimeError('This acceptance requires a psutil process peak RSS counter')


def tree_bytes(root):
    return sum(Path(directory, name).stat().st_size
               for directory, _, names in os.walk(root) for name in names)


def measure(output, name, operation):
    started = perf_counter()
    value = operation()
    measurement = dict(elapsed_seconds=perf_counter() - started, **peak_memory())
    write_json(output / (name + '.json'), value)
    return measurement


def register(catalog, path):
    registrations = read_json(path)
    if not isinstance(registrations, list) or not registrations:
        raise ValueError('registrations must be a nonempty list')
    for registration in registrations:
        catalog.register(**registration)
    return catalog.roots()


def bind_research(args, output, metrics, catalog):
    """Copy only explicitly selected existing formal inputs; do not manufacture data."""
    source = args.binding_manifest.resolve()
    manifest = read_json(source)
    selected = [task for task in manifest['tasks'] if task['id'] in args.binding_task]
    if len(selected) != len(set(args.binding_task)):
        raise ValueError('each binding task must name exactly one existing task')
    binding = output / 'binding'
    binding.mkdir()
    selected = copy.deepcopy(selected)
    provenance = []
    discovered_bindings = []
    registered = {root['root_id']: root for root in catalog.roots()}
    for task in selected:
        definition = read_json(source.parent / task['inputs']['definition'])
        declared = definition['preparation_audit']['bindings']
        for root_key, origin in declared.items():
            for kind, partitions in origin['partitions'].items():
                assets = list(catalog.iter_assets(data_type=kind))
                for partition in partitions:
                    matches = [asset for asset in assets
                               if asset['version'] == origin['version']
                               and origin['symbol'] in (asset['symbols'] or [])
                               and Path(asset['location']['path']) == Path(
                                   registered[asset['catalog_root']]['asset_root']
                                   or registered[asset['catalog_root']]['path']) / partition['path']]
                    if len(matches) != 1:
                        raise ValueError(f'formal input provenance is not uniquely discovered: {root_key}/{kind}/{partition["path"]}')
                    discovered_bindings.append(dict(task=task['id'], root_key=root_key,
                        asset_id=matches[0]['asset_id'], version=origin['version'],
                        partition=partition, location=matches[0]['location']))
        task_dir = binding / task['id']
        task_dir.mkdir()
        for key, locator in task['inputs'].items():
            original = (source.parent / locator).resolve()
            target = task_dir / (key + original.suffix)
            shutil.copyfile(original, target)
            task['inputs'][key] = target.relative_to(binding).as_posix()
            provenance.append(dict(task=task['id'], role=key, source=str(original),
                                   copied_to=str(target), bytes=target.stat().st_size))
    build = json.loads(importlib.resources.files('factorlab').joinpath(
        'resources/research-build.json').read_text(encoding='utf-8'))
    manifest.update(commit=build['commit'], tasks=selected)
    manifest_path = binding / 'manifest.json'
    write_json(manifest_path, manifest)
    write_json(binding / 'provenance.json', dict(source_manifest=str(source), inputs=provenance,
               discovered_bindings=discovered_bindings,
               qualification='INHERITED_UNCHANGED_FROM_SELECTED_INPUT_DEFINITIONS'))
    for action in ('validate', 'plan', 'local'):
        command = [sys.executable, '-I', '-m', 'factorlab.experiments.research_batch',
                   action, '--manifest', str(manifest_path)]
        if action == 'local':
            command += ['--wheel', str(args.wheel.resolve()), '--output', str(output / 'research-run')]
        else:
            command += ['--json']
        started = perf_counter()
        result = subprocess.run(command, cwd=output, capture_output=True, text=True,
                                encoding='utf-8')
        metrics['binding_' + action] = dict(elapsed_seconds=perf_counter() - started,
                                             returncode=result.returncode)
        (binding / (action + '.stdout')).write_text(result.stdout, encoding='utf-8')
        (binding / (action + '.stderr')).write_text(result.stderr, encoding='utf-8')
        result.check_returncode()
        if action != 'local':
            report = json.loads(result.stdout)
            if not report['valid'] or (action == 'plan' and not report['runnable']):
                raise ValueError('formal binding ' + action + ' refused selected inputs')


def sec_cutoffs(path):
    from factorlab.data.hub.hub import DataHub
    from factorlab.research.data_versions import ResearchDataAdapter
    request = read_json(path)
    hub = DataHub({'sec': ResearchDataAdapter(request['root'], request['version'])})
    options = {key: request[key] for key in ('security_id', 'start', 'end')}
    facts = hub.read('sec', 'financial_facts', **options).data
    cutoffs = {}
    for cutoff in request['cutoffs']:
        selected = hub.read('sec', 'financial_facts', **options, knowledge_as_of=cutoff).data
        cutoffs[cutoff] = dict(rows=len(selected), accessions=sorted(selected.accession.unique().tolist()))
    return dict(snapshot_rows=len(facts), original_evidenced_rows=int(facts.historical_evidence.sum()),
                cutoffs=cutoffs, qualification='ACCESSION_BOUND_FINANCIAL_FACTS_NOT_EVENT_OR_CREDIT_COHORT',
                unbound_requirements=dict(credit_risk=['qualified_default_or_distress_cohort',
                                                      'outcome_and_observation_contract'],
                                          fixed_income=['qualified_bond_contracts', 'curve_inputs']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='new private evidence directory')
    parser.add_argument('--registrations', type=Path, required=True)
    parser.add_argument('--changed-registrations', type=Path,
                        help='explicit already-published child roots; originals remain read-only')
    parser.add_argument('--requirements', type=Path, action='append', default=[])
    parser.add_argument('--supply-request', type=Path, action='append', default=[])
    parser.add_argument('--access-id', action='append', default=[])
    parser.add_argument('--sample-access', type=int, default=3, help='first bounded catalog IDs, 0..100')
    parser.add_argument('--sec-request', type=Path,
                        help='explicit root/version/security_id/start/end/cutoffs JSON for formal SEC reader')
    parser.add_argument('--binding-manifest', type=Path)
    parser.add_argument('--binding-task', action='append', default=[])
    parser.add_argument('--wheel', type=Path)
    args = parser.parse_args()
    if not 0 <= args.sample_access <= 100 or len(args.access_id) > 100:
        parser.error('access sample and explicit access IDs must each be bounded by 100')
    if any((args.binding_manifest, args.binding_task, args.wheel)) and not all(
            (args.binding_manifest, args.binding_task, args.wheel)):
        parser.error('binding requires --binding-manifest, --binding-task and --wheel')
    import factorlab
    from factorlab.experiments.research_data_catalog import AssetCatalog
    from factorlab.experiments.research_data_supply import plan_supply, execute_supply
    from factorlab.experiments import research_service
    package = Path(factorlab.__file__).resolve()
    if 'site-packages' not in package.parts:
        raise ValueError('run against an installed package, not a source checkout')
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    metrics = {}
    try:
        catalog = AssetCatalog(output / 'catalog.sqlite3')
        metrics['register'] = measure(output, 'registered-roots',
                                      lambda: register(catalog, args.registrations))
        metrics['cold_refresh'] = measure(output, 'cold-refresh', catalog.refresh)
        metrics['warm_refresh'] = measure(output, 'warm-refresh', catalog.refresh)
        metrics['query'] = measure(output, 'query', lambda: catalog.query(limit=25, offset=0))
        metrics['asset_counts'] = measure(output, 'asset-counts',
                                         lambda: dict(total=sum(1 for _ in catalog.iter_assets())))
        ids = list(args.access_id)
        if args.sample_access:
            ids += [asset['asset_id'] for asset in catalog.query(limit=args.sample_access)['assets']]
        ids = list(dict.fromkeys(ids))
        if len(ids) > 100:
            raise ValueError('combined access sample exceeds 100 IDs')
        metrics['access'] = measure(output, 'access', lambda: catalog.check_access(ids))
        for index, path in enumerate(args.requirements):
            requirement = read_json(path)
            metrics['match_' + str(index)] = measure(output, 'match-' + str(index),
                lambda: research_service.match(requirement, catalog=catalog.path, limit=25, offset=0))
        for index, path in enumerate(args.supply_request):
            request = read_json(path)
            started = perf_counter()
            plan = plan_supply(**request)
            metrics['supply_plan_' + str(index)] = dict(elapsed_seconds=perf_counter() - started,
                                                        **peak_memory())
            write_json(output / ('supply-plan-' + str(index) + '.json'), plan)
            if plan['no_op']:
                metrics['supply_noop_' + str(index)] = measure(output, 'supply-noop-' + str(index),
                    lambda: execute_supply(plan, output=output / ('noop-' + str(index)), catalog=catalog))
        if args.changed_registrations:
            register(catalog, args.changed_registrations)
            metrics['changed_refresh'] = measure(output, 'changed-refresh', catalog.refresh)
            for index, path in enumerate(args.requirements):
                metrics['changed_match_' + str(index)] = measure(output, 'changed-match-' + str(index),
                    lambda: research_service.match(read_json(path), catalog=catalog.path, limit=25, offset=0))
        if args.sec_request:
            metrics['sec_cutoffs'] = measure(output, 'sec-cutoffs', lambda: sec_cutoffs(args.sec_request))
        if args.binding_manifest:
            bind_research(args, output, metrics, catalog)
    finally:
        metrics.update(package=str(package), python=sys.version, **peak_memory(),
                       index_bytes=(output / 'catalog.sqlite3').stat().st_size
                       if (output / 'catalog.sqlite3').exists() else 0,
                       disk_scope='ONLY_NEW_OUTPUT_TREE_EXCLUDES_ORIGINAL_STORES',
                       network_acquisition_executed=False)
        write_json(output / 'metrics.json', metrics)
        # Include metrics itself in the observed own-tree bytes without iterating to a fixed point.
        write_json(output / 'disk-observation.json', dict(bytes_before_this_record=tree_bytes(output)))
    print(str(output / 'metrics.json'))


if __name__ == '__main__':
    main()
