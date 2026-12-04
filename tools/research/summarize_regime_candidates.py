"""Index every completed regime search declaration without another market replay."""
import argparse
import csv
import json
from pathlib import Path


def summarize(source, output):
    rows = []
    for kind in ('grid', 'signal'):
        for fold in sorted((Path(source) / kind).iterdir()):
            if not fold.is_dir() or not (fold / 'fixed').is_dir():
                continue
            for family in ('fixed', 'trend', 'risk'):
                path = fold / family / 'selection.json'
                selection = json.loads(path.read_text(encoding='utf-8'))
                for candidate in selection['search']['candidates']:
                    metrics = candidate.get('metrics', {})
                    rows.append(dict(kind=kind, fold=fold.name, family=family,
                        candidate_id=candidate['candidate_id'], status=candidate['status'],
                        selected=candidate['candidate_id'] == selection['selected_id'],
                        selectable=candidate['selectable'], reason=candidate.get('reason', ''),
                        mean_net_daily_return=candidate.get('mean_net_daily_return'),
                        net_return=metrics.get('net_return'), fills=metrics.get('fills'),
                        source=path.relative_to(source).as_posix()))
    with Path(output).open('x', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(summarize(args.source, args.output))
