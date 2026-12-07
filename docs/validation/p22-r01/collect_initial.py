"""Collect bounded installed-run receipts without executing or altering research."""
import argparse
import json
from pathlib import Path
import xml.etree.ElementTree as ET


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--local', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    state = load(args.local / 'p22-r01-joint-run/state.json')
    records = load(args.local / 'p22-r01-joint-results.json')['records']
    summaries = []
    for outcome in state['outcomes']:
        task = outcome['id']
        study = load(args.local / 'p22-r01-joint-run' / task / 'study.json')
        record = next(record for record in records if record['run_id'] == task)
        summaries.append(dict(task=task, state=outcome['state'], elapsed_seconds=outcome['elapsed_seconds'],
            study_qualification=study.get('qualification'),
            tracker_evidence_qualification=record['evidence_qualification'],
            tracker_financial_qualification=record['financial_qualification']))
    regression = []
    for name in ('initial-tests', 'system-smoke', 'supplement-smoke'):
        tree = ET.parse(args.local / f'p22-r01-{name}.xml')
        regression.append(dict(name=name, suites=[dict(suite.attrib) for suite in tree.getroot()]))
    funding = load(args.local / 'p22-r01-joint-run/r1-gate--bitget-72h-conditional/study.json')
    output = dict(schema_version=1, phase='INITIAL_ACCEPTANCE', commit=state['commit'],
        joint_state=state['state'], joint_elapsed_seconds=state['elapsed_seconds'], tasks=summaries,
        financial_question='Historical conditional association between Gate/Bitget funding differential and subsequent 72h relative log price returns',
        funding_difference=funding['result']['coefficients']['funding_difference'],
        family=funding['family'],
        inference_scope='Representative installation execution only; no replacement of original complete-family multiplicity evidence or new independent financial sample',
        regression=regression)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(output, stream, indent=2, allow_nan=False)
        stream.write('\n')


if __name__ == '__main__':
    main()
