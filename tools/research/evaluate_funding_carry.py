"""Evaluate complete fresh days under the frozen funding-carry primary family."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
import pandas as pd
from factorlab.research.automatic import write_json
from factorlab.metrics.robustness import RobustnessOptions, mean_uncertainty, holm_adjust


def evaluate(protocol, observation, output):
    contract = json.loads((protocol / 'prospective-contract.json').read_text())
    receipt = json.loads((observation / 'observation.json').read_text())
    config = contract['config']
    start = pd.Timestamp(receipt['start_utc'])
    complete_end = pd.Timestamp(receipt['end_exclusive_utc']).normalize()
    complete_days = (complete_end - start) // pd.Timedelta(days=1)
    calendar = pd.date_range(start, periods=complete_days, freq='D')
    def returns(root):
        daily = pd.read_csv(root / 'daily.csv', index_col=0)
        daily.index = pd.to_datetime(daily.index, utc=True).normalize()
        return daily['return'].reindex(calendar)
    main = returns(observation)
    series = [main, *[main - returns(observation / 'benchmarks' / name) for name in (
        'DYNAMIC_EQUAL_WEIGHT', 'DYNAMIC_INVERSE_VOLATILITY')]]
    options = RobustnessOptions(**{k: v for k, v in config['inference'].items()
        if k != 'annualization_days'}, holding_days=3, min_coverage=1.)
    results = []
    for name, values in zip(config['primary_family']['metrics'], series):
        result = mean_uncertainty(values, signal_dates=len(calendar), options=options, identity=name)
        statistic = result['hac_statistic']
        p = result['hac_p_value']
        result['one_sided_p_value'] = p / 2 if statistic >= 0 else 1 - p / 2
        results.append(dict(metric=name, **result))
    adjusted = holm_adjust([r['one_sided_p_value'] for r in results], family_size=3)
    for result, p in zip(results, adjusted):
        result['holm_p_value'] = p
    audits = json.loads((observation / 'independent-audits.json').read_text())
    account_ok = all(a['passed'] for a in audits.values())
    eligible = (len(calendar) >= config['candidate_gate']['minimum_fresh_complete_days']
        and account_ok and main.notna().all() and (1 + main).prod() > 1
        and all(r['mean'] > 0 and r['holm_p_value'] <= config['primary_family']['p_max']
                for r in results))
    public_results = json.loads(pd.DataFrame(results).to_json(orient='records', double_precision=15))
    write_json(output, dict(fresh_complete_days=len(calendar), primary_family=public_results,
        accounting_passed=account_ok, financial_status=(
            'STATISTICAL_GATE_PASSED_REQUIRES_RISK_AND_COST_REVIEW' if eligible else
            'ACCUMULATING_NOT_CONFIRMED' if len(calendar) < config['candidate_gate']['minimum_fresh_complete_days'] else 'PRIMARY_GATE_NOT_PASSED'),
        automatic_deployment=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--protocol', type=Path, required=True)
    parser.add_argument('--observation', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    evaluate(args.protocol, args.observation, args.output)
