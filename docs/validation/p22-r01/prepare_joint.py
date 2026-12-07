"""Bind a bounded integration study to retained inputs and an installed commit."""
import argparse
import json
from pathlib import Path
import runpy
import shutil


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--econometrics-source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--commit', required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    fixed = args.output / 'fixed'
    runpy.run_path(str(args.repo / 'tools/research/prepare_fixed_income.py'))['prepare'](fixed, args.commit)
    credit = args.output / 'credit'
    runpy.run_path(str(args.repo / 'tools/research/p22_04_prepare.py'))['prepare'](
        credit, args.repo / 'docs/validation/p22-04/data-audit.json', args.commit)
    tasks = []
    for directory, prefix, selected in ((fixed, 'fixed', None), (credit, 'credit', {'real-cohort-audit', 'controlled-logistic', 'controlled-survival', 'controlled-ratings', 'controlled-financial', 'controlled-portfolio'})):
        manifest = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
        for task in manifest['tasks']:
            if selected is not None and task['id'] not in selected:
                continue
            task['id'] = prefix + '-' + task['id']
            task['inputs'] = {key: prefix + '/' + value for key, value in task['inputs'].items()}
            tasks.append(task)
    source = args.econometrics_source
    definitions = json.loads((source / 'definitions.json').read_text(encoding='utf-8'))
    selected = {'r1_gate__bitget_72h_conditional', 'r1_gate__bitget_72h_conditional_rolling'}
    economic = args.output / 'econometrics'
    economic.mkdir()
    for item in definitions['tasks']:
        if item['id'] not in selected:
            continue
        for relative in item['inputs'].values():
            destination = economic / relative
            if not destination.exists():
                shutil.copyfile(source / relative, destination)
        tasks.append(dict(id=item['id'].replace('_', '-'), entry='financial_econometrics', parameters={},
            inputs={key: 'econometrics/' + value for key, value in item['inputs'].items()},
            device='cpu', memory_budget_mb=1024, gpu_memory_limit_mb=None, timeout_seconds=300,
            outputs=['definition.json', 'study.json']))
    (args.output / 'manifest.json').write_text(json.dumps(dict(schema_version=1, commit=args.commit,
        timeout_seconds=1800, budget_cu=0, tasks=tasks), indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
