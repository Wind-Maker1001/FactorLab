"""Chronological quality forecasts using only matured training targets."""
import numpy as np
import pandas as pd

from factorlab.metrics.robustness import RobustnessOptions, mean_uncertainty, holm_adjust


BASELINES = ('no_warning', 'recent_mature_rank_ic', 'fixed_calendar_maintenance')


def quality_targets(rank_ic, *, future_days, minimum_days):
    """Target origins are t+1..t+H; no dependence on label-arrival order."""
    values = pd.Series(rank_ic, copy=True, dtype=float)
    target = pd.Series(np.nan, index=values.index)
    for i in range(len(values) - future_days):
        block = values.iloc[i + 1:i + future_days + 1]
        if block.notna().sum() >= minimum_days:
            target.iloc[i] = block.mean()
    return target


def forecast_contrasts(rank_ic, signals, *, future_days=20, recent_days=20,
                       label_lag=2, min_target_days=16, min_train=60, calendar_days=20,
                       target_available_at=None, decision_at=None):
    """Fixed expanding OLS; embargo covers future origin window and label lag.

    Without supplied information timestamps the result is explicitly a
    hypothetical historical availability replay, never as-known-then evidence.
    """
    quality = pd.Series(rank_ic, dtype=float)
    if not quality.index.is_unique or not quality.index.is_monotonic_increasing:
        raise ValueError('Unique ordered full trading calendar required')
    signals = signals.reindex(quality.index)
    if signals.columns.duplicated().any():
        raise ValueError('Unique warning signal names required')
    target = quality_targets(quality, future_days=future_days, minimum_days=min_target_days)
    recent = quality.shift(label_lag).rolling(recent_days, min_periods=min_target_days).mean()
    position = np.arange(len(quality))
    base = dict(no_warning=np.ones((len(quality), 1)),
                recent_mature_rank_ic=np.column_stack([np.ones(len(quality)), recent]),
                fixed_calendar_maintenance=np.column_stack([np.ones(len(quality)),
                                                           (position % calendar_days) / calendar_days]))
    if (target_available_at is None) != (decision_at is None):
        raise ValueError('Both target availability and forecast decision times required')
    actual = target_available_at is not None
    if actual:
        releases = pd.to_datetime(target_available_at.reindex(quality.index), utc=True)
        decisions = pd.to_datetime(decision_at.reindex(quality.index), utc=True)
        if decisions.isna().any():
            raise ValueError('Complete decision clock required')
    rows = []
    for signal in signals:
        extra = signals[signal].to_numpy(dtype=float)
        for baseline, design in base.items():
            augmented = np.column_stack([design, extra])
            for i in range(len(quality) - future_days):
                if not np.isfinite(augmented[i]).all() or not np.isfinite(target.iloc[i]):
                    continue
                # Strictly before the decision: purge overlapping targets and
                # embargo even when a revised label is reported unusually early.
                eligible = position + future_days + label_lag < i
                if actual:
                    eligible &= (releases < decisions.iloc[i]).fillna(False).to_numpy()
                eligible &= np.isfinite(augmented).all(axis=1) & target.notna().to_numpy()
                if eligible.sum() < min_train:
                    continue
                y = target.to_numpy()[eligible]
                x, z = design[eligible], augmented[eligible]
                # OLS rank deficiency is mathematically supported by the
                # minimum-norm solution, not a fallback forecast.
                a = design[i] @ np.linalg.lstsq(x, y, rcond=None)[0]
                b = augmented[i] @ np.linalg.lstsq(z, y, rcond=None)[0]
                outcome = target.iloc[i]
                rows.append(dict(date=quality.index[i], calendar_slot=i, signal=signal, baseline=baseline,
                    target=float(outcome), baseline_forecast=float(a), augmented_forecast=float(b),
                    loss_difference=float((outcome-a)**2-(outcome-b)**2),
                    training_origins=int(eligible.sum())))
    return pd.DataFrame(rows, columns=['date', 'calendar_slot', 'signal', 'baseline', 'target', 'baseline_forecast',
        'augmented_forecast', 'loss_difference', 'training_origins']), dict(
        qualification='AS_KNOWN_THEN' if actual else 'HYPOTHETICAL_AVAILABILITY_HISTORICAL_REPLAY',
        estimand='PAIRED_BASELINE_MINUS_AUGMENTED_SQUARED_ERROR', future_days=future_days,
        recent_days=recent_days, embargo_days=label_lag, fit='EXPANDING_OLS_NO_HYPERPARAMETER_SEARCH')


def infer_contrasts(contrasts, candidates, *, options, family_size):
    """Keep all declared candidates, including unavailable and failed contrasts."""
    options = RobustnessOptions(**options)
    rows = []
    for candidate in candidates:
        selected = contrasts
        for name, value in candidate.items():
            selected = selected[selected[name] == value]
        values = selected.loss_difference.to_numpy(dtype=float)
        if 'calendar_slot' in selected:
            # Retain gaps inside the held-out test calendar, not training slots.
            values = selected.set_index('calendar_slot').loss_difference.reindex(
                range(int(selected.calendar_slot.min()), int(selected.calendar_slot.max())+1)
                ).to_numpy() if len(selected) else values
        scheduled = len(values)
        if 'calendar_slot' in selected and 'year' in selected and len(selected):
            scheduled = sum(int(group.calendar_slot.max()-group.calendar_slot.min()+1)
                            for _, group in selected.groupby('year'))
        evidence = mean_uncertainty(values, signal_dates=scheduled, options=options,
                                    identity='/'.join(str(v) for v in candidate.values()))
        rows.append(dict(**candidate, **evidence, eligible_origins=int(np.isfinite(values).sum())))
    adjusted = holm_adjust([row['hac_p_value'] for row in rows], family_size=family_size)
    for row, p in zip(rows, adjusted):
        row['holm_p_value'] = float(p)
    return rows
