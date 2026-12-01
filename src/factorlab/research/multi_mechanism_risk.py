"""Daily conditional risk of frozen, already net-of-cost candidate returns."""
from pathlib import Path
import json
from time import perf_counter

import numpy as np
import pandas as pd

from factorlab.compute import ComputeConfig
from factorlab.research.monte_carlo import MonteCarloConfig, MonteCarloInput, MonteCarloRunner, _loss_tail
from factorlab.research.regime_jump import (
    CalibrationError, JumpConfig, JumpStress, PathPlan, RegimeBootstrap, RegimeConfig,
)

SEEDS = (1729, 104729, 130363, 155921, 196613)
PILOT = 2000
MAX_PATHS = 100_000
BUDGET_SECONDS = 120.


def _correlation(x, y):
    if len(x) < 3 or np.std(x) == 0 or np.std(y) == 0:
        return None
    return float(np.corrcoef(x, y)[0, 1])


def _diagnostics(returns):
    history, pairs = [], []
    for name in returns:
        x = returns[name].dropna().to_numpy(dtype=float)
        losses = np.maximum(-x, 0)
        total = losses.sum()
        history.append(dict(candidate=name, observations=len(x),
            daily_cvar95=_loss_tail(-x, .95)[1] if len(x) >= 20 else None,
            loss_day_contribution_hhi=float(np.square(losses / total).sum()) if total else None,
            largest_loss_day_share=float(losses.max() / total) if total else None))
    for i, a in enumerate(returns):
        for b in returns.columns[i + 1:]:
            data = returns[[a, b]].dropna()
            x, y = data[a].to_numpy(), data[b].to_numpy()
            mask = ((x <= np.quantile(x, .05)) & (y <= np.quantile(y, .05))) if len(x) >= 20 else np.zeros(len(x), bool)
            pairs.append(dict(left=a, right=b, observations=len(x),
                correlation=_correlation(x, y), joint_tail_observations=int(mask.sum()),
                lower_tail_joint_probability=float(mask.mean()) if len(x) >= 20 else None,
                conditional_joint_lower_tail_correlation=_correlation(x[mask], y[mask])))
    return history, pairs


def _validate(frame, name):
    if not isinstance(frame.index, pd.DatetimeIndex) or not frame.index.is_monotonic_increasing or frame.index.has_duplicates:
        raise ValueError(f'{name} requires a unique increasing DatetimeIndex')
    if frame.columns.has_duplicates or any(not isinstance(c, str) or not c for c in frame):
        raise ValueError(f'{name} requires unique nonempty candidate names')
    values = frame.to_numpy(dtype=float)
    if np.isinf(values).any() or (values <= -1).any():
        raise ValueError(f'{name} requires finite simple net returns > -1, or missing observations')


def _models(series, candidate):
    times = pd.DatetimeIndex(series.index)
    times = times.tz_localize('UTC') if times.tz is None else times.tz_convert('UTC')
    x = series.to_numpy(dtype=float)
    logs = np.log1p(x)
    mean, vol = float(logs.mean()), float(logs.std(ddof=1))
    assets = (candidate,)
    common = dict(weights=[1.], assets=assets)
    models = {
        'gbm': MonteCarloInput(**common, drift=[mean + .5 * vol**2], volatility=[vol]),
        'moving_block_bootstrap': MonteCarloInput(**common, historical_returns=x[:, None],
            timestamps=times.tz_localize(None).to_numpy(), available_at=times.tz_localize(None).to_numpy(),
            as_of=times[-1].tz_localize(None).to_datetime64()),
    }
    source = dict(source='training_candidate_daily_net_returns', data_version='1')
    models['jump'] = JumpStress(assets=assets, initial_prices=[1.], as_of=times[-1], source=source,
        config=JumpConfig(log_drift=(mean,), volatility=(vol,), jump_probability=.02,
                          jump_log_sizes=(float(np.quantile(logs, .01)),)))
    # Preserve actual observation cadence; never fill missing days with invented returns.
    if len(times) >= 80 and np.all(np.diff(times.asi8) == np.diff(times.asi8)[0]):
        try:
            models['regime'] = RegimeBootstrap(returns=x[:, None], timestamps=times, available_at=times,
                as_of=times[-1], threshold_as_of=times[len(times) // 2], assets=assets,
                initial_prices=[1.], source=source,
                config=RegimeConfig(block_size=5, lookback=10, reference_asset=candidate))
        except CalibrationError as exc:
            models['regime'] = str(exc)
    else:
        models['regime'] = 'insufficient equally spaced training history'
    return models


def _simulate(model, fitted, device, deadline):
    if isinstance(fitted, str):
        return dict(status='insufficient_training_support', reason=fitted)
    samples = [[] for _ in SEEDS]
    previous = None
    rounds = []
    target = PILOT
    status = 'path_cap'
    while True:
        if perf_counter() >= deadline:
            status = 'time_budget'
            break
        for i, seed in enumerate(SEEDS):
            # Disjoint deterministic child streams for successive increments.
            child = int(np.random.SeedSequence([seed, len(rounds)]).generate_state(1)[0])
            count = target - sum(len(a) for a in samples[i])
            if model in ('gbm', 'moving_block_bootstrap'):
                result = MonteCarloRunner(MonteCarloConfig(model=model, n_paths=count, n_steps=1,
                    dt=1., seed=child, block_size=5, batch_size=min(count, 2000),
                    compute=ComputeConfig(device=device))).run(fitted)
                draw = result.terminal_returns
            else:
                plan = PathPlan(n_paths=count, n_steps=1, batch_size=256, seed=child)
                draw = np.concatenate([p[:, -1, 0] / p[:, 0, 0] - 1 for _, p in fitted.batches(plan)])
            samples[i].append(draw)
        estimates = np.array([_loss_tail(-np.concatenate(s), .95)[1] for s in samples])
        estimate = float(estimates.mean())
        half_width = float(2.776445105 * estimates.std(ddof=1) / np.sqrt(len(SEEDS)))
        change = abs(estimate - previous) if previous is not None else None
        rounds.append(dict(paths=target * len(SEEDS), daily_cvar95=estimate,
                           ci95_half_width=half_width, adjacent_change=change))
        if change is not None and half_width <= .0025 and change <= .001:
            status = 'converged'
            break
        if target * len(SEEDS) >= MAX_PATHS:
            break
        previous = estimate
        target = min(target * 2, MAX_PATHS // len(SEEDS))
    if not rounds:
        return dict(status=status, paths=0, daily_cvar95=None, ci95_half_width=None, rounds=[])
    return dict(status=status, **{k: v for k, v in rounds[-1].items() if k != 'adjacent_change'},
                seed_cvar95=estimates.tolist(), rounds=rounds)


def run_risk(returns: pd.DataFrame, training_returns: pd.DataFrame, output: Path, device='cpu'):
    """Write risk.json and three CSV tables; return the JSON-compatible report.

    Columns are candidate strategies' daily simple *net* returns, not asset prices.
    Only training_returns calibrates models. Diagnostics and sample-support filtering
    use returns; they never refit a selected candidate. All simulation horizons are
    one day. The CI is Student-t across five independent seed CVaR estimates.
    """
    _validate(returns, 'returns')
    _validate(training_returns, 'training_returns')
    ComputeConfig(device=device)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    history, pairs = _diagnostics(returns)
    deadline = perf_counter() + BUDGET_SECONDS
    scenarios, excluded = [], []
    for candidate in returns:
        if candidate not in training_returns or returns[candidate].count() < 20 or training_returns[candidate].count() < 20:
            excluded.append(dict(candidate=candidate, reason='requires 20 observed diagnostic and training rows'))
            continue
        for model, fitted in _models(training_returns[candidate].dropna(), candidate).items():
            scenarios.append(dict(candidate=candidate, model=model,
                execution_device=device if model in ('gbm', 'moving_block_bootstrap') else 'cpu',
                **_simulate(model, fitted, device, deadline)))
    report = dict(schema_version=1, horizon_days=1, seeds=list(SEEDS),
        scope='Frozen realized net-return distribution conditional risk; no dynamic strategy rerun or future funding recalculation.',
        jump_assumptions='2% daily event probability; training 1% log-return quantile added to Gaussian background; stress, not fitted jump probabilities.',
        concentration_definition='HHI and maximum share of historical negative daily P&L magnitudes within each candidate; not asset exposure attribution.',
        convergence=dict(pilot_paths_per_seed=PILOT, max_paths_per_candidate_model=MAX_PATHS,
            ci95_half_width=.0025, adjacent_change=.001, budget_seconds=BUDGET_SECONDS,
            interval='Student-t df=4 across independent seed CVaR estimates; Monte Carlo error only'),
        historical=history, dependence=pairs, scenarios=scenarios, excluded=excluded)
    (output / 'risk.json').write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
    pd.DataFrame(history).to_csv(output / 'historical_risk.csv', index=False)
    pd.DataFrame(pairs).to_csv(output / 'dependence.csv', index=False)
    pd.DataFrame([{k: v for k, v in r.items() if k not in ('rounds', 'seed_cvar95')} for r in scenarios]).to_csv(output / 'scenarios.csv', index=False)
    return report
