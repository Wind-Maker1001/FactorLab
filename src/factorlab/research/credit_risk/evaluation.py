"""Binary probability evaluation; PR area is average precision, not trapezoidal AUC."""
import numpy as np
import pandas as pd
from sklearn.metrics import (average_precision_score, brier_score_loss, log_loss,
                             roc_auc_score, roc_curve)


def _metrics(frame, probability):
    y, p = frame.label.to_numpy(), frame[probability].to_numpy()
    result = {"rows": len(frame), "events": int(y.sum()), "event_rate": float(y.mean()),
              "mean_pd": float(p.mean()), "brier": float(brier_score_loss(y, p)),
              "log_loss": float(log_loss(y, p, labels=[0, 1])),
              "roc_auc": None, "average_precision": None, "ks": None,
              "ranking_status": "single_class", "pr_area_convention": "average_precision"}
    if np.unique(y).size == 2:
        fpr, tpr, _ = roc_curve(y, p)
        result.update(roc_auc=float(roc_auc_score(y, p)),
                      average_precision=float(average_precision_score(y, p)),
                      ks=float(np.max(tpr - fpr)), ranking_status="defined")
    return result


def _bins(frame, probability, count):
    edges = np.linspace(0, 1, count + 1)
    groups = pd.cut(frame[probability], edges, include_lowest=True)
    return [{"lower": float(edges[i]), "upper": float(edges[i + 1]),
             "rows": len(part), "mean_pd": None if part.empty else float(part[probability].mean()),
             "event_rate": None if part.empty else float(part.label.mean())}
            for i, (_, part) in enumerate(frame.groupby(groups, observed=False))]


def _independent(frame, key, probability):
    # Each issuer/event contributes once, irrespective of repeated security snapshots.
    rows = frame.dropna(subset=[key]).groupby(key, sort=True).agg(
        label=("label", "max"), **{probability: (probability, "max")}).reset_index()
    return {"aggregation": "one_group_max_label_max_pd", "groups": len(rows),
            "metrics": None if rows.empty else _metrics(rows, probability), "rows": rows}


def evaluate(predictions, *, probability="pd", bins=10, risk_groups=5, window="Q"):
    """Return unweighted test reports, including one-unit-per-issuer/event views.

    Risk groups use tied-score-preserving quantiles; fewer groups can result.
    Event reports exclude null event IDs, rather than merging unrelated negatives.
    """
    frame = pd.DataFrame(predictions).copy()
    if frame.empty or not frame.label.isin([0, 1]).all():
        raise ValueError("Nonempty binary outcomes required")
    p = frame[probability].to_numpy(dtype=float)
    if not np.isfinite(p).all() or ((p < 0) | (p > 1)).any():
        raise ValueError("Finite probabilities in [0,1] required")
    if type(bins) is not int or bins < 1 or type(risk_groups) is not int or risk_groups < 1:
        raise ValueError("Positive integer bin/group counts required")
    quantiles = np.unique(np.quantile(p, np.linspace(0, 1, risk_groups + 1)))
    frame["risk_group"] = (pd.cut(p, quantiles, include_lowest=True, duplicates="drop")
                           if len(quantiles) > 1 else "all")
    risk = [{"group": str(group), **_metrics(part, probability)}
            for group, part in frame.groupby("risk_group", observed=True)]
    dates = pd.to_datetime(frame.observation_at, utc=True).dt.tz_localize(None)
    windows = [{"window": str(group), **_metrics(part, probability)}
               for group, part in frame.groupby(dates.dt.to_period(window), sort=True)]
    return {"metrics": _metrics(frame, probability),
            "calibration_bins": _bins(frame, probability, bins), "risk_groups": risk,
            "windows": windows, "issuer": _independent(frame, "issuer_id", probability),
            "event_group": _independent(frame, "event_group_id", probability)}
