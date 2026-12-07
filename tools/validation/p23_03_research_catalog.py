"""Query historical evidence through the installed catalog CLI, without research execution."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time


TRACKERS = {
    'p19-grid': 'p19-r01-traded-grid-pinned-dispatch/local/tracker',
    'p20-models': 'p20-r01-model-suite-v1/tracker',
    'p20-standard': 'p20-r01-standard-suite-v1/tracker',
    'p22-joint': 'p22-r01-joint-run/tracker',
    'p22-final': 'p22-r01-final-joint-run/tracker',
    'p22-cli': 'p22-r01-cli-work/run/tracker',
    'p22-real': 'p22-06-real-run-v2/run/tracker',
}
MAINTENANCE = {
    'p21-natural': 'p21-05-natural-ridge-v5/maintenance.sqlite',
    'historical-maintenance': 'p21-05-historical-acceptance-v3/maintenance.sqlite',
}
REPORTS = {
    'p19-report': 'docs/validation/p19-r01/REPORT.md',
    'p20-report': 'docs/validation/p20-r01/REPORT.md',
    'p21-report': 'docs/validation/p21-05/REPORT.md',
    'p22-report': 'docs/validation/p22-r01/REPORT.md',
}


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n',
                    encoding='utf-8')


def peak_working_set(process):
    """Read the retained Windows process handle, including its lifetime high-water mark."""
    class Counters(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in (
                'PeakWorkingSetSize', 'WorkingSetSize', 'QuotaPeakPagedPoolUsage',
                'QuotaPagedPoolUsage', 'QuotaPeakNonPagedPoolUsage',
                'QuotaNonPagedPoolUsage', 'PagefileUsage', 'PeakPagefileUsage')]

    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    get_info = ctypes.WinDLL('psapi', use_last_error=True).GetProcessMemoryInfo
    get_info.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    get_info.restype = wintypes.BOOL
    if not get_info(wintypes.HANDLE(int(process._handle)), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return counters.PeakWorkingSetSize


class Acceptance:
    def __init__(self, args):
        self.args = args
        self.raw = args.output / 'private'
        self.raw.mkdir(parents=True, exist_ok=True)
        self.measurements = []
        self.failures = []

    def cli(self, name, *arguments):
        command = [sys.executable, '-I', str(Path(__file__).resolve()), '--measure-cli',
                   *map(str, arguments), '--catalog', str(self.args.catalog), '--json']
        environment = dict(os.environ)
        environment.pop('PYTHONPATH', None)
        environment['PYTHONIOENCODING'] = 'utf-8'
        started = time.perf_counter()
        process = subprocess.Popen(command, cwd=self.raw, env=environment,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stdout, stderr = process.communicate()
        elapsed = time.perf_counter() - started
        # Keep exact bytes and diagnostics private, even when the CLI fails.
        (self.raw / (name + '.stdout')).write_bytes(stdout)
        (self.raw / (name + '.stderr')).write_bytes(stderr)
        save(self.raw / (name + '.command.json'), command)
        measurement = dict(case=name, returncode=process.returncode, elapsed_seconds=elapsed)
        if sys.platform == 'win32':
            resource_lines = [line for line in stderr.splitlines() if line.startswith(b'CATALOG_RESOURCE ')]
            if resource_lines:
                measurement.update(json.loads(resource_lines[-1].split(b' ',1)[1]))
            else:
                self.failures.append(name + ':peak_measurement')
        self.measurements.append(measurement)
        try:
            result = json.loads(stdout)
        except (ValueError, UnicodeDecodeError):
            self.failures.append(name + ':invalid_json')
            return {}
        if process.returncode or result.get('ok') is False:
            self.failures.append(name + ':cli_failure')
        return result

    def fixture_cases(self):
        """Exercise metadata lifecycle only; these fixtures assert no financial finding."""
        import shutil
        from factorlab.experiments.tracker import ExperimentTracker
        root = self.raw/'fixtures'
        root.mkdir(exist_ok=False)
        left = ExperimentTracker(root/'left')
        left.create_experiment('fixture',dict(model='engineering-fixture',parameters={},factors=[],
            dataset={'identity':'controlled'},label={'target':'fixture'},
            windows={'train':None,'validation':None,'test':['2024-01-01','2024-01-02']},
            walk_forward={'protocol':'engineering-only'},costs={'commission':0}))
        def append(identifier, evaluation='base'):
            left.append_run('fixture',identifier,code={'commit':None,'tree':None},environment={},command=[],
                status='SUCCEEDED',qualification='SYNTHETIC',
                validation={'sample_hash':'fixture','evaluation':{'benchmark':'fixture',
                    'capital_definition':'fixture','protocol':evaluation}})
        append('a')
        shutil.copytree(root/'left',root/'right')
        right = ExperimentTracker(root/'right')
        right.append_run('fixture','b',code={'commit':None,'tree':None},environment={},command=[],
            status='SUCCEEDED',qualification='SYNTHETIC',validation={'sample_hash':'different',
            'evaluation':{'benchmark':'fixture','capital_definition':'fixture','protocol':'different'}})
        manifest = dict(interface_version=1,roots=[dict(id='fixture-root',path=str(root))],sources=[
            dict(id='fixture-'+name,kind='tracker',root='fixture-root',path=name) for name in ('left','right')])
        registry=self.raw/'fixture-registry.json'
        save(registry,manifest)
        self.cli('fixture-configure','research-catalog','configure','--registry',registry)
        self.cli('fixture-initial-refresh','research-catalog','refresh','--max-bytes','268435456')
        comparable=self.cli('fixture-comparable','compare','--run-ref','fixture-left:a','--run-ref','fixture-right:a')
        incompatible=self.cli('fixture-incomparable','compare','--run-ref','fixture-left:a','--run-ref','fixture-right:b')
        append('z')
        incremental=self.cli('fixture-incremental-refresh','research-catalog','refresh','--max-bytes','268435456')
        (root/'left').rename(root/'moved')
        unavailable=self.cli('fixture-unavailable','research-catalog','refresh','--max-bytes','268435456')
        unavailable_state=next(s['state'] for s in unavailable.get('sources',[]) if s['id']=='fixture-left')
        manifest['sources'][0]['path']='moved'
        save(registry,manifest)
        self.cli('fixture-relocate','research-catalog','configure','--registry',registry)
        recovered=self.cli('fixture-relocated-refresh','research-catalog','refresh','--max-bytes','268435456')
        checks=dict(comparable=comparable.get('comparable') is True,
            incomparable=incompatible.get('comparable') is False,
            incremental_changed_one=incremental.get('changed')==1,
            unavailable_preserved=unavailable_state=='UNAVAILABLE',
            relocated_recovered=recovered.get('complete') is True)
        self.failures.extend('fixture:'+name for name,passed in checks.items() if not passed)
        return checks

    def run(self):
        args = self.args
        sources = [dict(id=key, root='research', path=value, kind='tracker')
                   for key, value in TRACKERS.items()]
        sources += [dict(id=key, root='research', path=value, kind='maintenance')
                    for key, value in MAINTENANCE.items()]
        sources += [dict(id=key, root='repository', path=value, kind='report')
                    for key, value in REPORTS.items()]
        manifest = dict(interface_version=1, roots=[
            dict(id='research', path=str(args.research_root)),
            dict(id='repository', path=str(args.repository_root))], sources=sources)
        registry = self.raw / 'registry.json'
        save(registry, manifest)
        missing = [source['id'] for source in sources
                   if not ((args.repository_root if source['root'] == 'repository'
                            else args.research_root) / source['path']).exists()]
        self.cli('configure', 'research-catalog', 'configure', '--registry', registry)
        refresh = self.cli('refresh', 'research-catalog', 'refresh', '--max-records', '1000',
                           '--max-bytes', '268435456')
        cold = self.cli('results-cold', 'results', '--limit', '1000')
        warm = self.cli('results-warm', 'results', '--limit', '1000')
        records = cold.get('records', [])
        if cold.get('next_cursor'):
            self.failures.append('historical_set_exceeds_query_bound')
        if not refresh.get('complete'):
            self.failures.append('refresh_incomplete')
        if records != warm.get('records', []):
            self.failures.append('cold_warm_record_mismatch')
        counts = Counter(row['reference']['store_id'] for row in records)
        kinds = Counter(row['reference']['record_kind'] for row in records)
        waiting = Counter()
        for row in records:
            if row['reference']['store_id'] == 'p21-natural':
                summary = row['summary']
                # Count structured state/reason fields, not incidental prose mentions.
                for field in ('state', 'reason'):
                    value = summary.get(field)
                    if isinstance(value, str) and 'WAIT' in value.upper():
                        waiting[field] += 1
        runs = [row for row in records if row['reference']['record_kind'] == 'run']
        outcomes = Counter()
        for row in runs:
            summary = row['summary']
            if summary.get('status') == 'FAILED':
                outcomes['failed_runs'] += 1
            financial = summary.get('financial_results') or {}
            financial_summary = financial.get('summary') or {}
            status = financial_summary.get('financial_status')
            if status is not None:
                outcomes['financial_status_present'] += 1
                for label in ('NEGATIVE', 'FAILED', 'PASS', 'REJECT', 'INSUFFICIENT', 'BLOCKED'):
                    if label in str(status).upper():
                        outcomes['financial_' + label.lower()] += 1
            for metrics_key in ('portfolio_metrics', 'prediction_metrics'):
                metrics = summary.get(metrics_key) or {}
                outcomes['negative_numeric_metrics'] += sum(
                    isinstance(value, (int, float)) and not isinstance(value, bool) and value < 0
                    for value in metrics.values())
        by_id = defaultdict(list)
        for row in runs:
            by_id[row['reference']['run_id']].append(row)
        duplicate_groups = [rows for rows in by_id.values()
                            if len({row['reference']['store_id'] for row in rows}) > 1]
        if runs:
            reference = runs[0]['reference']
            self.cli('result', 'result', reference['run_id'], '--store-id', reference['store_id'])
            for field in ('model', 'status', 'qualification', 'entry'):
                summary_key = {'qualification': 'evidence_qualification',
                               'entry': 'research_entry'}.get(field, field)
                value = runs[0]['summary'].get(summary_key)
                if value is not None:
                    self.cli('filter-' + field, 'results', '--limit', '1000', '--filter',
                             field + '=' + json.dumps(value, ensure_ascii=False))
        else:
            self.failures.append('no_tracker_runs')
        for source_id in REPORTS:
            report = self.cli('historical-' + source_id, 'results', '--limit', '1000',
                              '--filter', 'store_id=' + json.dumps(source_id))
            if len(report.get('records', [])) != 1:
                self.failures.append(source_id + ':missing_report')
        pair = duplicate_groups[0][:2] if duplicate_groups else runs[:2]
        for index, row in enumerate(duplicate_groups[0][:2] if duplicate_groups else []):
            ref = row['reference']
            resolved = self.cli('same-id-result-' + str(index), 'result', ref['run_id'],
                                '--store-id', ref['store_id'])
            if resolved.get('reference') != dict(store_id=ref['store_id'], run_id=ref['run_id']):
                self.failures.append('same_id_reference_resolution_mismatch')
        comparison_comparable = None
        if len(pair) == 2:
            refs = []
            for row in pair:
                ref = row['reference']
                refs.extend(['--run-ref', ref['store_id'] + ':' + ref['run_id']])
            comparison = self.cli('compare', 'compare', *refs)
            comparable = comparison.get('comparable')
            comparison_comparable = comparable if isinstance(comparable, bool) else None
            self.cli('reuse', 'reuse', *refs)
        else:
            self.failures.append('insufficient_comparison_runs')
        if not duplicate_groups:
            self.failures.append('same_run_id_across_stores_not_observed')
        if not waiting:
            self.failures.append('natural_waiting_not_observed')
        lifecycle_checks = self.fixture_cases()
        summary = dict(
            fixture_lifecycle_checks=lifecycle_checks,
            interface_version=1, research_executed=False,
            query_temperature='fresh CLI process each time; cold/warm catalog access, not OS cache eviction',
            registered_source_count=len(sources), missing_source_ids=missing,
            refresh_complete=refresh.get('complete', False),
            refresh_record_count=refresh.get('record_count'),
            query_record_count=len(records), records_by_source=dict(counts),
            records_by_kind=dict(kinds),
            coverage_state_counts=dict(Counter(row['state'] for row in cold.get('coverage', []))),
            same_run_id_cross_store_groups=len(duplicate_groups),
            natural_waiting_field_counts=dict(waiting),
            outcome_counts=dict(outcomes), comparison_comparable=comparison_comparable,
            catalog_index_bytes=args.catalog.stat().st_size if args.catalog.exists() else 0,
            measurements=self.measurements, failures=self.failures,
            passed=not self.failures)
        # Whitelist-only aggregates: never copy source strings, references, CLI payloads or errors.
        save(args.output / 'public-summary.json', summary)
        save(self.raw / 'missing-sources.json', [source for source in sources if source['id'] in missing])
        print(json.dumps(summary, indent=2, allow_nan=False))
        return 0 if summary['passed'] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path,
                        help='FactorLab-local output directory; only public-summary.json is publishable')
    parser.add_argument('--research-root', required=True, type=Path,
                        help='Explicit FactorLab-local historical research root')
    parser.add_argument('--repository-root', required=True, type=Path)
    args = parser.parse_args()
    for field in ('catalog', 'output', 'research_root', 'repository_root'):
        setattr(args, field, getattr(args, field).resolve())
    if args.output.is_relative_to(args.repository_root):
        parser.error('--output must be outside the repository: raw evidence contains private paths')
    if args.catalog.is_relative_to(args.repository_root):
        parser.error('--catalog must be outside the repository')
    return Acceptance(args).run()


if __name__ == '__main__':
    if sys.argv[1:2] == ['--measure-cli']:
        import runpy
        from types import SimpleNamespace
        sys.argv = ['factorlab-research',*sys.argv[2:]]
        try:
            runpy.run_module('factorlab.experiments.research_batch',run_name='__main__')
        finally:
            if sys.platform == 'win32':
                resource = dict(peak_working_set_bytes=peak_working_set(SimpleNamespace(_handle=-1)))
                print('CATALOG_RESOURCE '+json.dumps(resource),file=sys.stderr)
    else:
        raise SystemExit(main())
