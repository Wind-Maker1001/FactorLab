"""Frozen F01 scalar ablation using the original public targets and replay engine.

Run ``python -m factorlab.research.multi_mechanism_overlay --help`` for the explicit
freeze/run boundary. Historical results are reused pseudo-OOS, never promotion.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, is_dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.research.champion import SelectionPolicy, paired_evidence
from factorlab.research.multi_mechanism import known_funding, load_panel
from factorlab.research.multi_mechanism_execution import replay
from factorlab.research.multi_mechanism_signals import HOURS_PER_YEAR, target_weights
from factorlab.research.supplement_metrics import execution_metrics, return_metrics


DYNAMIC = ('B', 'C', 'D', 'E')


def _json_value(value):
    if is_dataclass(value):
        return _json_value(asdict(value))
    if isinstance(value, Enum):
        return _json_value(value.value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, dict):
        return {str(k): _json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(v) for v in value]
    if isinstance(value, (datetime, pd.Timestamp, Path)):
        return str(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return float(value) if np.isfinite(value) else None
    return value


def _write(path, value):
    Path(path).write_text(json.dumps(_json_value(value), indent=2, allow_nan=False), encoding='utf-8')


def freeze(original_path, specification_path, destination, commit):
    """Persist complete configuration before any supplemental performance replay."""
    original = json.loads(Path(original_path).read_text(encoding='utf-8'))
    spec = json.loads(Path(specification_path).read_text(encoding='utf-8'))
    selected = [c for c in original['candidate_registry'] if c['id'] in spec['bases']]
    if len(selected) != 6 or {c['id'] for c in selected} != set(spec['bases']):
        raise ValueError('F01 requires the exact six original base definitions')
    if any(c['vol_target'] != spec['public_risk_ceiling'] for c in selected):
        raise ValueError('original public risk ceiling must be preserved')
    dimensions = (len(original['folds']), len(original['symbols']), len(original['cost_cases']))
    if dimensions != (spec['expected_folds'], spec['expected_symbols'], spec['expected_cost_cases']):
        raise ValueError('original study dimensions differ from frozen F01 design')
    frozen = dict(original=original, overlay=spec, code_commit=commit,
        original_config_sha256=hashlib.sha256(Path(original_path).read_bytes()).hexdigest(),
        specification_sha256=hashlib.sha256(Path(specification_path).read_bytes()).hexdigest(),
        independent_oos=False, promotion_allowed=False)
    # Exclusive creation prevents a subsequent run silently replacing its declaration.
    with Path(destination).open('x', encoding='utf-8') as stream:
        json.dump(frozen, stream, indent=2, allow_nan=False)
    return frozen


def scalar_targets(close, rates, candidate, specification):
    """Return original A weights and four causal scalar reductions, all <= A.

    Covariance projects today's *original* post-15%-ceiling weights; the added
    10% ceiling therefore cannot increase the original risk budget.
    """
    base = target_weights(close, candidate, funding=rates)
    long = candidate['long_hours']
    returns = close.pct_change(fill_method=None)
    variance = pd.Series(0., index=close.index)
    for i, symbol in enumerate(close.columns):
        for j in range(i, len(close.columns)):
            other = close.columns[j]
            weight = (1 if i == j else 2) * base[symbol] * base[other]
            contribution = weight * returns[symbol].rolling(long).cov(returns[other])
            variance += contribution.where(weight.ne(0), 0.)
    vol = np.sqrt(variance.clip(lower=0) * HOURS_PER_YEAR)
    b = (specification['additional_volatility_ceiling'] / vol).clip(upper=1).fillna(0.)
    b = b.mask(vol == 0, 1.)
    state = close.pct_change(long, fill_method=None).mean(axis=1)
    regime = specification['market_state']
    c = pd.Series(np.where(state > 0, regime['positive_multiplier'], regime['nonpositive_multiplier']), index=close.index)
    gross = base.sum(axis=1)
    weighted = (base * rates).sum(axis=1)
    missing = ((base > 0) & rates.isna()).any(axis=1)
    funding = specification['funding']
    d = pd.Series(np.where(weighted <= 0, funding['nonpositive_multiplier'], funding['positive_multiplier']), index=close.index)
    d = d.mask(missing & (gross > 0), funding['missing_active_rate_multiplier'])
    scalars = pd.DataFrame(dict(B=b, C=c, D=d), index=close.index)
    scalars['E'] = scalars.B * scalars.C * scalars.D
    signals = pd.DataFrame(dict(base_gross=gross, annual_base_vol=vol,
        market_state_return=state, weighted_known_funding=weighted,
        missing_active_funding=missing), index=close.index).join(scalars)
    return base, scalars, signals


def calibrate(base, scalars, train):
    """Train-rebalance mean target gross matching, not realized-performance fit."""
    start, end = map(pd.Timestamp, train)
    mask = (base.index >= start) & (base.index < end)
    gross = base.loc[mask].sum(axis=1)
    denominator = float(gross.sum())
    if not len(gross):
        raise ValueError('empty training rebalance calendar')
    values = {arm: float((gross * scalars.loc[mask, arm]).sum() / denominator)
              if denominator else 0. for arm in DYNAMIC}
    return dict(train=list(train), rebalance_observations=len(gross),
        base_target_gross_sum=denominator, scalars=values)


def _weights(base, scalars, calibration, arm):
    if arm == 'A':
        return base
    if arm.startswith('static_'):
        return base * calibration['scalars'][arm.removeprefix('static_')]
    return base.mul(scalars[arm], axis=0)


def _states(close, definition):
    settings = definition['state_diagnostics']
    market = close.resample('D').last().pct_change(fill_method=None).mean(axis=1)
    vol = market.rolling(settings['volatility_lookback_days']).std()
    direction = (1 + market).rolling(settings['direction_lookback_days']).apply(np.prod, raw=True) - 1
    end = pd.Timestamp(definition['folds'][0]['train'][1])
    cutoff = float(vol.loc[vol.index < end].quantile(settings['high_volatility_train_quantile']))
    states = pd.Series(np.select([vol > cutoff, direction > settings['bull_threshold'],
        direction < settings['bear_threshold']], ['high_volatility', 'bull', 'bear'], default='range'), index=market.index)
    return states, cutoff


def _window_targets(weights, start, end):
    # Keep exactly the same prior warmup signal that the original replay uses.
    prior = weights.loc[weights.index < start].iloc[-1:]
    return pd.concat([prior, weights.loc[(weights.index >= start) & (weights.index < end)]])


def _comparisons(series, specification):
    policy = SelectionPolicy(**specification['inference'])
    rows = []
    for base in specification['bases']:
        for contrast in specification['primary_contrasts']:
            left, right = contrast.split('-')
            keys = [(base, arm, specification['primary_case']) for arm in (left, right)]
            parts = [series.get(key, []) for key in keys]
            # Incomplete arms remain in the predeclared family; never compare a subset.
            if any(len(p) != specification['expected_folds'] for p in parts):
                rows.append(dict(base=base, contrast=contrast, status='INCOMPLETE_CELLS',
                    family_size=specification['primary_family_size']))
                continue
            frames = [pd.concat([frame.assign(fold=i) for i, frame in enumerate(p)]).sort_index()
                      for p in parts]
            navs = [pd.DataFrame(dict(date=f.index, strategy_return=f['return'].to_numpy(),
                                     fold=f.fold.to_numpy())) for f in frames]
            evidence = paired_evidence(navs[0], navs[1], policy, specification['primary_family_size'])
            rows.append(dict(base=base, contrast=contrast, case=specification['primary_case'],
                independent_oos=False, promotion_allowed=False, **evidence))
    return rows


def run(frozen_path, data_path, output):
    frozen_path, output = Path(frozen_path), Path(output)
    frozen_bytes = frozen_path.read_bytes()
    frozen = json.loads(frozen_bytes)
    definition, spec = frozen['original'], frozen['overlay']
    output.mkdir(parents=True, exist_ok=True)
    cells_root = output / 'cells'
    cells_root.mkdir(exist_ok=False)
    _write(output / 'frozen-input.json', frozen)
    with Path(data_path).open('rb') as stream:
        data_sha256 = hashlib.file_digest(stream, 'sha256').hexdigest()
    if data_sha256 != definition['data_sha256']:
        raise ValueError('panel differs from original frozen data identity')
    _write(output / 'provenance.json', dict(frozen_sha256=hashlib.sha256(frozen_bytes).hexdigest(),
        data_sha256=data_sha256, code_commit=frozen['code_commit'],
        independent_oos=False, promotion_allowed=False))
    bars, funding = load_panel(data_path, definition)
    close = pd.DataFrame({s: f.close for s, f in bars.items()})
    rates = known_funding(close, funding)
    candidates = {c['id']: c for c in definition['candidate_registry']}
    prepared, calibrations = {}, {}
    for identifier in spec['bases']:
        base, scalars, signals = scalar_targets(close, rates, candidates[identifier], spec)
        cadence = definition['rebalance_hours']
        base, scalars, signals = base.iloc[::cadence], scalars.iloc[::cadence], signals.iloc[::cadence]
        prepared[identifier] = (base, scalars, signals)
        signals.to_csv(output / f'{identifier}-signals.csv')
        calibrations[identifier] = {fold['id']: calibrate(base, scalars, fold['train']) for fold in definition['folds']}
    # Every fold's static controls are locked before the first supplemental test replay.
    _write(output / 'calibrations.json', calibrations)
    states, cutoff = _states(close, definition)
    _write(output / 'state-calibration.json', dict(high_volatility_cutoff=cutoff,
        train_end=definition['folds'][0]['train'][1], settings=definition['state_diagnostics']))
    rows, failures, series, regimes, return_rows = [], [], {}, [], []
    for fold in definition['folds']:
        start, end = map(pd.Timestamp, fold['test'])
        # Retain the prior rebalance timestamp as well as volume history so a
        # delayed prior signal cannot be remapped to the first scored bar.
        history_hours = definition['rebalance_hours'] + 2 + max(c['delay_bars'] for c in definition['cost_cases'])
        window_bars = {s: f.loc[(f.index >= start-pd.Timedelta(hours=history_hours)) & (f.index < end)] for s, f in bars.items()}
        window_funding = {s: f.loc[(f.timestamp >= start) & (f.timestamp < end)] for s, f in funding.items()}
        for identifier in spec['bases']:
            base, scalars, signals = prepared[identifier]
            calibration = calibrations[identifier][fold['id']]
            for arm in spec['arms']:
                targets = _window_targets(_weights(base, scalars, calibration, arm), start, end)
                for case in definition['cost_cases']:
                    identity = dict(base=identifier, arm=arm, fold=fold['id'], case=case['id'])
                    root = cells_root / fold['id'] / identifier / arm / case['id']
                    root.mkdir(parents=True)
                    targets.to_csv(root / 'targets.csv')
                    try:
                        snapshots = []
                        costs = definition['execution']
                        result = replay(window_bars, targets, window_funding, definition['rules'], start,
                            end-pd.Timedelta(hours=1), capital=definition['initial_capital_usdt'],
                            fee_rate=costs['fee_rate']*case['fee_multiplier'],
                            slippage_bps=costs['slippage_bps']*case['slippage_multiplier'],
                            participation=costs['participation']*case['capacity_multiplier'],
                            fill_ratio=case['fill_ratio'], delay_bars=case['delay_bars'],
                            observer=snapshots.append)
                        result['hourly'] = pd.DataFrame(snapshots).set_index('timestamp')
                        result['hourly'].to_csv(root / 'hourly.csv')
                        result['daily'].to_csv(root / 'daily.csv')
                        result['fills'].to_csv(root / 'fills.csv', index=False)
                        _write(root / 'audit.json', result['audit'])
                        _write(root / 'residuals.json', result['residuals'])
                        delayed = targets.copy()
                        delayed.index += pd.Timedelta(hours=case['delay_bars'])
                        measured = execution_metrics(result, window_bars, definition['initial_capital_usdt'], delayed)
                        on_test = (signals.index >= start) & (signals.index < end)
                        activity = signals.loc[on_test, 'base_gross'] > 0
                        measured.update({f'{a}_trigger_count': int(((scalars.loc[on_test, a] < 1) & activity).sum()) for a in DYNAMIC})
                        measured['rebalance_count'] = int(on_test.sum())
                        _write(root / 'metrics.json', measured)
                        rows.append({**identity, 'base_id': identifier,
                            'relative_path': str(root.relative_to(output)), 'status': 'SUCCEEDED', **measured})
                        for timestamp, daily_row in result['daily'].iterrows():
                            return_rows.append(dict(date=timestamp, base_id=identifier, arm=arm,
                                case=case['id'], fold=fold['id'], strategy_return=float(daily_row['return'])))
                        series.setdefault((identifier, arm, case['id']), []).append(result['daily'])
                        for state, daily in result['daily'].groupby(states.reindex(result['daily'].index.normalize()).to_numpy()):
                            regimes.append(dict(**identity, state=state, descriptive_only=True, **return_metrics(daily['return'])))
                    except (ValueError, ArithmeticError) as exc:
                        failure = dict(**identity, error=repr(exc))
                        failures.append(failure)
                        _write(root / 'failure.json', failure)
                    # Persist completed cells and failures in the same pass, not at run end.
                    _write(output / 'failures.json', failures)
    pd.DataFrame(rows).to_csv(output / 'metrics.csv', index=False)
    pd.DataFrame(rows).to_csv(output / 'cells.csv', index=False)
    pd.DataFrame(return_rows).to_csv(output / 'returns.csv', index=False)
    pd.DataFrame(regimes).to_csv(output / 'states.csv', index=False)
    aggregate = []
    for (base, arm, case), parts in series.items():
        combined = pd.concat(parts).sort_index()
        combined.to_csv(output / f'{base}-{arm}-{case}-daily.csv')
        aggregate.append(dict(base=base, arm=arm, case=case, folds=len(parts),
            complete=len(parts) == spec['expected_folds'], **return_metrics(combined['return'])))
    pd.DataFrame(aggregate).to_csv(output / 'aggregate-metrics.csv', index=False)
    descriptive = []
    for identifier in spec['bases']:
        for case in definition['cost_cases']:
            for contrast in spec['primary_contrasts']:
                left, right = contrast.split('-')
                parts = [series.get((identifier, arm, case['id']), []) for arm in (left, right)]
                if any(len(p) != spec['expected_folds'] for p in parts):
                    continue
                paired = pd.concat([pd.concat(p)['return'].rename(arm)
                    for p, arm in zip(parts, (left, right))], axis=1).dropna()
                left_metrics, right_metrics = return_metrics(paired[left]), return_metrics(paired[right])
                descriptive.append(dict(base_id=identifier, case=case['id'], contrast=contrast,
                    descriptive_only=True, days=len(paired),
                    **{f'delta_{name}': left_metrics[name]-right_metrics[name]
                       if left_metrics[name] is not None and right_metrics[name] is not None else None
                       for name in left_metrics}))
    pd.DataFrame(descriptive).to_csv(output / 'descriptive-comparisons.csv', index=False)
    evidence = _comparisons(series, spec)
    _write(output / 'paired-comparisons.json', evidence)
    pd.DataFrame(evidence).to_csv(output / 'paired-comparisons.csv', index=False)
    report = dict(expected_cells=spec['expected_cells'], source_commit=frozen['code_commit'],
        completed_cells=len(rows), failed_cells=len(failures), primary_contrasts=len(evidence),
        status='COMPLETE' if len(rows) == spec['expected_cells'] else 'INCOMPLETE',
        independent_oos=False, promotion_allowed=False)
    _write(output / 'summary.json', report)
    _write(output / 'report.json', report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    declaration = sub.add_parser('freeze')
    declaration.add_argument('--original', required=True)
    declaration.add_argument('--specification', required=True)
    declaration.add_argument('--output', required=True)
    declaration.add_argument('--commit', required=True)
    execution = sub.add_parser('run')
    execution.add_argument('--frozen', required=True)
    execution.add_argument('--data', required=True)
    execution.add_argument('--output', required=True)
    args = parser.parse_args()
    if args.command == 'freeze':
        freeze(args.original, args.specification, args.output, args.commit)
    else:
        run(args.frozen, args.data, args.output)


if __name__ == '__main__':
    main()
