"""Bounded attribution of already disclosed allocation paths; no optimization."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import platform
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'src'))
from factorlab.research.monte_carlo import _loss_tail


def metrics(values):
    values = np.asarray(values)
    return {'observations': len(values), 'net_return': float(np.prod(1 + values) - 1),
            'annualized_volatility': float(values.std(ddof=1) * np.sqrt(252)),
            'cvar95': float(_loss_tail(-values, .95)[1])}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--study-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    study = json.loads((args.study_root / 'study.json').read_text())
    cohort = json.loads((args.study_root / 'cohort.json').read_text())
    sources = [Path(cohort['source_package']) / f for f in cohort['source_files']]
    frames = {name: pd.read_parquet(path) for name, path in zip(('v179', 'v182'), sources)}
    if not frames['v179'].index.equals(frames['v182'].index):
        raise ValueError('source calendars differ')
    returns = pd.DataFrame({name: frame.net_daily for name, frame in frames.items()})
    returns.index = pd.to_datetime(returns.index, utc=True).normalize()
    baseline = study['methods']['equal']['daily']
    dates = [r['at'] for r in baseline]
    tail = np.argsort([r['net_return'] for r in baseline], kind='stable')[:math.ceil(.05 * len(dates))]
    output = {'qualification': study['qualification'], 'estimand': study['estimand'],
              'protocol_identity': study['protocol_identity'], 'environment': {
                  'python': sys.version, 'platform': platform.platform(), 'numpy': np.__version__, 'pandas': pd.__version__},
              'inputs': [{'path': str(p), 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
                         for p in [args.study_root / 'study.json', args.study_root / 'protocol.json', args.study_root / 'cohort.json', *sources]],
              'common_tail_dates': [dates[i] for i in tail], 'methods': {}}
    for name, arm in study['methods'].items():
        if arm['status'] != 'COMPLETED' or [r['at'] for r in arm['daily']] != dates:
            raise ValueError(f'ineligible arm {name}')
        values = np.array([r['net_return'] for r in arm['daily']])
        decisions = {r['at']: r for r in arm['decisions']}
        weights = np.array([list(r['weights'].values()) for r in arm['decisions']])
        result = {'inherited_metrics': study['economic_metrics'][name],
                  'windows': [], 'decisions': len(decisions), 'weights_v179': {
                      'mean': float(weights[:, 0].mean()), 'min': float(weights[:, 0].min()), 'max': float(weights[:, 0].max())},
                  'mean_adjacent_target_l1': float(np.abs(np.diff(weights, axis=0)).sum(axis=1).mean()),
                  'common_tail_mean_loss': float(-values[tail].mean()),
                  'common_tail_mean_return_difference_vs_equal': float((values[tail] - np.array([baseline[i]['net_return'] for i in tail])).mean()),
                  'cost_scenarios': {}}
        for indices in np.array_split(np.arange(len(values)), 3):
            result['windows'].append({'first': dates[indices[0]], 'last': dates[indices[-1]], **metrics(values[indices])})
        for bps in (0, 5, 10):
            capital = np.zeros(2)
            cash = 10000.
            replay, components, costs = [], [], []
            for at in dates:
                before = cash + capital.sum()
                cost = 0.
                if at in decisions:
                    w = np.array([decisions[at]['weights'][s] for s in ('v179', 'v182')])
                    lo, hi = 0., before
                    for _ in range(64):
                        nav = (lo + hi) / 2
                        if nav + bps / 10000 * np.abs(nav * w - capital).sum() > before:
                            hi = nav
                        else:
                            lo = nav
                    nav = (lo + hi) / 2
                    cost = bps / 10000 * np.abs(nav * w - capital).sum()
                    capital = nav * w
                    cash = nav * .05
                contribution = capital * returns.loc[pd.Timestamp(at), ['v179', 'v182']].to_numpy() / before
                capital *= 1 + returns.loc[pd.Timestamp(at), ['v179', 'v182']].to_numpy()
                replay.append(float((cash + capital.sum()) / before - 1))
                components.append(contribution)
                costs.append(cost / before)
            if bps == 5:
                np.testing.assert_allclose(replay, values, rtol=1e-10, atol=1e-12)
                result['baseline_replay_max_absolute_error'] = float(np.max(np.abs(np.array(replay) - values)))
                result['common_tail_loss_components'] = {
                    'v179': float(-np.array(components)[tail, 0].mean()),
                    'v182': float(-np.array(components)[tail, 1].mean()),
                    'transfer_cost': float(np.array(costs)[tail].mean())}
            result['cost_scenarios'][str(bps)] = metrics(replay)
        output['methods'][name] = result
    args.output.write_text(json.dumps(output, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    print(json.dumps({name: {'windows': r['windows'], 'weight': r['weights_v179'],
                           'cost_returns': {k: v['net_return'] for k, v in r['cost_scenarios'].items()},
                           'tail': r['common_tail_mean_loss'], 'tail_components': r['common_tail_loss_components']}
                      for name, r in output['methods'].items()}, indent=2))


if __name__ == '__main__':
    main()
