"""Retain statistical results and compact resource evidence from offline runs."""
import argparse
import json
from pathlib import Path


def resource_summary(sample):
    processes = sample['processes']
    return dict(observed_at_utc=sample['observed_at_utc'],
                tree_pss_kib=sum(p['pss_kib'] for p in processes),
                tree_rss_kib=sum(p['rss_kib'] for p in processes),
                processes=[{k: p[k] for k in ('role', 'rss_kib', 'pss_kib', 'swap_kib', 'cgroup')}
                           for p in processes])


def study_summary(root, name, extension, independent):
    primary = json.loads((root / name).read_text())
    extra = json.loads((root / extension).read_text())
    control = json.loads((root / independent).read_text())
    cells = {s['parameters']['name']: s for s in primary['scenarios']}
    cells.update({s['parameters']['name']: s for s in extra['scenarios']})
    cells['joint_independent'] = control['scenarios'][0]
    for cell in cells.values():
        cell['parameters'].setdefault('settlement_loading', .75)
    return dict(evidence=primary['evidence'], calibration=primary['calibration'],
                environment=primary['environment'], rng=primary['rng'],
                plan=primary['plan'], extension_plan=extra['plan'],
                independent_plan=control['plan'], scenarios=list(cells.values()),
                paired_contrasts_initial=[p for p in primary['paired_contrasts']
                                          if p['scenario'] != 'joint_independent'],
                paired_contrasts_extended=[p for p in extra['paired_contrasts']
                                           if p['scenario'] != 'joint_independent'],
                runs=[dict(file=f, elapsed_seconds=d['elapsed_seconds'])
                      for f, d in ((name, primary), (extension, extra), (independent, control))])


def build(root):
    benchmarks = []
    for path in sorted((root / 'benchmark').glob('*.json')):
        if path.name == 'commands.json':
            continue
        d = json.loads(path.read_text())
        result = {k: d[k] for k in ('evidence', 'environment', 'config', 'received', 'processed',
                  'measurement_seconds', 'messages_per_second', 'parent_cpu_seconds',
                  'pipeline_cpu_seconds', 'sampler_cpu_seconds', 'recomputed_relations',
                  'relation_count', 'queue_peak', 'stages', 'storage', 'rss_peak_kib', 'cache')}
        result['config'] = {k: v for k, v in result['config'].items() if k != 'output'}
        result['before'] = resource_summary(d['before'])
        result['initialized'] = resource_summary(d['initialized'])
        result['final'] = resource_summary(d['final'])
        result['samples'] = [dict(elapsed_seconds=s['elapsed_seconds'], messages=s['messages'],
                                  resource=resource_summary(s['capacity'])) for s in d['samples']]
        if 'profile_cumulative_top30' in d:
            result['profile_cumulative_top30'] = d['profile_cumulative_top30']
        benchmarks.append(result)
    coexist = json.loads((root / 'coexist.json').read_text())
    for key in ('before', 'initialized', 'final'):
        coexist[key] = resource_summary(coexist[key])
    coexist['samples'] = [dict(elapsed_seconds=s['elapsed_seconds'],
                              resource=resource_summary(s['capacity'])) for s in coexist['samples']]
    worker = coexist['worker']
    for key in ('baseline', 'final'):
        worker[key] = resource_summary(worker[key])
    native_worker = json.loads((root / 'worker-native.json').read_text())
    for key in ('baseline', 'final'):
        native_worker[key] = resource_summary(native_worker[key])
    return dict(schema_version=1,
                native_worker=native_worker,
                mounted_identity_profile=json.loads((root / 'identity-windows-mount.json').read_text()),
                scenario=study_summary(root, 'stress-final.json', 'stress-tail-extension.json',
                                       'independent-final.json'),
                indicative_cost=study_summary(root, 'history-stress-final.json',
                                              'history-tail-extension.json', 'history-independent-final.json'),
                benchmarks=benchmarks, coexist=coexist,
                decimal_crosscheck=json.loads((root / 'decimal-crosscheck-final.json').read_text()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    content = json.dumps(build(args.results), indent=2, allow_nan=False)
    content = content.replace('/mnt/d/Code/FactorLab-worktrees/pm-04-stress-performance/', '')
    with args.output.open('x') as stream:
        stream.write(content + '\n')


if __name__ == '__main__':
    main()
