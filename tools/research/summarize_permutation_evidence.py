"""Summarize retained path statistics without rerunning financial calculations."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))

from factorlab.metrics.robustness import holm_adjust
from factorlab.research.permutation import empirical_report, EMPIRICAL_TIE_RTOL, EMPIRICAL_TIE_ATOL


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--equity', type=Path, required=True)
    parser.add_argument('--grid', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    evidence = {}
    family = []
    for label, path in (('equity', args.equity), ('grid', args.grid)):
        result = json.loads(path.read_text())
        observed = result['observed']
        variants = list(dict.fromkeys(row['variant'] for row in result['paths']))
        reports = {}
        descriptions = {}
        for variant in variants:
            rows = [r for r in result['paths'] if r['variant'] == variant]
            report = empirical_report(observed, rows, seed=result.get('seed', 1904),
                null_hypothesis=variant, requested_paths=len(rows))
            reports[variant] = {key: value for key, value in report.items() if key != 'paths'}
            for statistic, details in report['statistics'].items():
                family.append(dict(study=label, null=variant, statistic=statistic,
                                   raw_p=details['p_value'], complete=report['status'] == 'completed'))
            descriptions[variant] = {
                statistic: dict(mean=float(np.mean(values)), median=float(np.median(values)),
                                q05=float(np.quantile(values, .05)), q95=float(np.quantile(values, .95)))
                for statistic in observed
                if (values := [r['statistics'][statistic] for r in rows if r['status'] == 'completed'])}
        evidence[label] = dict(observed=observed, reports=reports, distributions=descriptions,
                               performance=result['performance'],
                               identity=result.get('input_identity', result.get('identity')),
                               paths=[{key: value for key, value in row.items() if key != 'evidence'}
                                      for row in result['paths']])
        if label == 'equity':
            evidence[label]['observed_evidence'] = result['observed_evidence']
            evidence[label]['cost_risk'] = {
                variant: {version: {metric: float(np.mean([
                    row['evidence'][version]['summary'][metric] for row in result['paths']
                    if row['variant'] == variant and row['status'] == 'completed']))
                    for metric in ('fees', 'slippage_usd', 'turnover_usd', 'fills')}
                    for version in result['definition']['strategies']} for variant in variants}
    # A single conservative family also covers the separately frozen Grid study.
    indices = [i for i, row in enumerate(family) if row['complete']]
    adjusted = holm_adjust([family[i]['raw_p'] for i in indices], family_size=len(family))
    for row in family:
        row['holm_p'] = None
    for i, p in zip(indices, adjusted):
        family[i]['holm_p'] = float(p)
    evidence.update(family=family, family_size=len(family),
                    tie_tolerance=dict(rtol=EMPIRICAL_TIE_RTOL, atol=EMPIRICAL_TIE_ATOL))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(evidence, indent=2, allow_nan=False) + '\n')
    print(json.dumps(dict(family=family, performance={k: evidence[k]['performance']
                                                   for k in ('equity', 'grid')})), flush=True)


if __name__ == '__main__':
    main()
