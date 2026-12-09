"""Descriptive, retrospective diagnostics for frozen prediction ensembles."""
from __future__ import annotations

from dataclasses import asdict
from itertools import combinations

import numpy as np
import pandas as pd

from factorlab.dataset.identity import frame_hash
from factorlab.evaluation.contracts import EvaluationResult, _dates, _finite, _metric
from factorlab.metrics.prediction import _correlation


def evaluate_ensemble(evaluation, name, result, members, *, labels, folds,
                      top_k=20, minimum_cross_section=2):
    """Keep labels separate from fusion and evaluate directed member scores.

    Pairwise ranks are average percentile ranks on each pair's common support.
    Disagreement is descriptive score/rank dispersion, never uncertainty.
    """
    definition = result.definition
    ids = [member.member_id for member in definition.members]
    if set(members) != set(ids):
        raise ValueError("receipt membership differs from frozen definition")
    expected = result.predictions[["date", "symbol"]].copy()
    expected = evaluation._sample(expected, ["date", "symbol"])
    target = evaluation.context.label
    outcomes = labels[["date", "symbol", target]].copy()
    outcomes["date"] = _dates(outcomes.date)
    _finite(outcomes, [target], missing=True)
    if outcomes.duplicated(["date", "symbol"]).any():
        raise ValueError("unique retrospective labels required")
    sample = expected.merge(outcomes, on=["date", "symbol"], how="left", validate="one_to_one")
    sample["fold"] = pd.Series(index=sample.index, dtype=object)
    assigned = pd.Series(0, index=sample.index)
    for row in folds.itertuples():
        mask = sample.date.ge(pd.Timestamp(row.test_start)) & sample.date.lt(pd.Timestamp(row.test_end))
        sample.loc[mask, "fold"] = row.fold
        assigned += mask.astype(int)
    if not assigned.eq(1).all():
        raise ValueError("each evaluation date requires exactly one test fold")
    index = pd.MultiIndex.from_frame(expected)
    scores = pd.DataFrame(index=index)
    receipts = {"ensemble": result.receipt.receipt_id, "definition": definition.definition_id,
                "labels": frame_hash(outcomes), "contributions": frame_hash(result.contributions),
                "coverage": frame_hash(result.coverage)}
    for member in definition.members:
        receipt = members[member.member_id]
        if receipt.receipt_id not in result.receipt.source_ids:
            raise ValueError("member receipt differs from fusion sources")
        rows = receipt.predictions.set_index(["date", "symbol"])
        if not rows.index.isin(index).all():
            raise ValueError("member predictions outside ensemble universe")
        scores[member.member_id] = rows.score.reindex(index) * member.direction
        receipts["member:" + member.member_id] = receipt.receipt_id
    if "fusion" in ids:
        raise ValueError("fusion is reserved for the fused output")
    scores["fusion"] = result.predictions.set_index(["date", "symbol"]).score.reindex(index)
    daily, summaries, ties, pairs, errors = [], [], [], [], []
    metrics = {}
    for model in scores:
        frame = sample.assign(score=scores[model].to_numpy())
        evaluated = evaluation.predictions(name + ":" + model, frame, folds=folds,
            top_k=top_k, minimum_cross_section=minimum_cross_section)
        daily.append(evaluated.tables["daily"].assign(model=model))
        summaries.append(evaluated.tables["summary"].assign(model=model))
        metrics.update({model + ":" + key: value for key, value in evaluated.metrics.items()})
        receipts["folds"] = evaluated.receipts["folds"]
        for date, cross in frame.groupby("date", sort=True):
            finite = cross.score.dropna()
            counts = finite.value_counts()
            tied = int(counts[counts.gt(1)].sum())
            ties.append({"date": date, "fold": cross.fold.iloc[0], "model": model,
                "scored_observations": len(finite), "tied_observations": tied,
                "tie_fraction": tied / len(finite) if len(finite) else np.nan,
                "excess_duplicates": len(finite) - finite.nunique()})
            residual = (cross.score - cross[target]).dropna()
            errors.append({"date": date, "fold": cross.fold.iloc[0], "model": model,
                "observations": len(residual), "mae": residual.abs().mean(),
                "mse": residual.pow(2).mean(), "mean_error": residual.mean()})
    for date, cross in scores.groupby(level="date", sort=True):
        fold = sample.loc[sample.date.eq(date), "fold"].iloc[0]
        for left, right in combinations(scores.columns, 2):
            common = cross[[left, right]].dropna()
            ranks = common.rank(method="average", pct=True)
            n = len(common)
            pairs.append({"date": date, "fold": fold, "left": left, "right": right,
                "left_observations": int(cross[left].notna().sum()),
                "right_observations": int(cross[right].notna().sum()),
                "paired_observations": n,
                "score_correlation": _correlation(common[left], common[right], "pearson") if n >= minimum_cross_section else np.nan,
                "rank_correlation": _correlation(common[left], common[right], "spearman") if n >= minimum_cross_section else np.nan,
                "mean_absolute_rank_disagreement": (ranks[left] - ranks[right]).abs().mean(),
                "mean_absolute_score_disagreement": (common[left] - common[right]).abs().mean()})
    contributions = result.contributions.copy()
    effective = contributions.groupby(["date", "symbol"], sort=True).effective_weight.agg(
        effective_members=lambda values: int(values.gt(0).sum()),
        effective_member_count=lambda values: 1 / values.pow(2).sum() if values.pow(2).sum() else np.nan).reset_index()
    dispersion = scores[ids].std(axis=1, ddof=0).where(scores[ids].notna().sum(axis=1).ge(2))
    effective = effective.merge(dispersion.rename("member_prediction_disagreement").reset_index(),
                                on=["date", "symbol"], validate="one_to_one")
    effective = effective.merge(sample[["date", "symbol", "fold"]], on=["date", "symbol"], validate="one_to_one")
    tables = {"daily": pd.concat(daily, ignore_index=True),
        "summary": pd.concat(summaries, ignore_index=True), "ties": pd.DataFrame(ties),
        "correlations": pd.DataFrame(pairs), "errors": pd.DataFrame(errors),
        "effective_members": effective, "coverage": result.coverage.copy(),
        "contributions": contributions, "scores": scores.reset_index()}
    tables["coverage"] = tables["coverage"].merge(
        sample[["date", "fold"]].drop_duplicates(), on="date", validate="one_to_one")
    stability = []
    for table, keys, columns in (
        ("coverage", [], ["coverage", "expected_securities", "supported_securities", "output_securities"]),
        ("ties", ["model"], ["tie_fraction", "excess_duplicates"]),
        ("correlations", ["left", "right"], ["score_correlation", "rank_correlation", "mean_absolute_rank_disagreement", "mean_absolute_score_disagreement"]),
        ("errors", ["model"], ["mae", "mse", "mean_error"]),
        ("effective_members", [], ["effective_members", "effective_member_count", "member_prediction_disagreement"])):
        # Equal-date weighting prevents larger cross-sections dominating windows.
        data = tables[table].groupby(["fold", "date", *keys], dropna=False)[columns].mean().reset_index()
        for key, group in data.groupby(["fold", *keys], dropna=False):
            key = key if isinstance(key, tuple) else (key,)
            identity = dict(zip(["fold", *keys], key))
            for column in columns:
                values = group[column]
                stability.append({**identity, "diagnostic": table, "metric": column,
                    "mean": values.mean(), "std": values.std(), "valid_dates": int(values.count()),
                    "calendar_dates": len(group)})
    tables["window_stability"] = pd.DataFrame(stability)
    metrics["fusion:score_coverage"] = _metric(tables["daily"].loc[tables["daily"].model.eq("fusion"), "score_coverage"].mean())
    return EvaluationResult(name, "ensemble", evaluation.context, metrics, tables, receipts,
        {"definition": asdict(definition), "top_k": top_k,
         "minimum_cross_section": minimum_cross_section,
         "direction": "declared directions applied before member diagnostics",
         "pair_support": "pairwise complete scores per date; average percentile ranks on common support",
         "tie_fraction": "observations in groups of equal scores divided by scored observations",
         "excess_duplicates": "scored observations minus distinct scores",
         "effective_member_count": "inverse sum of squared effective weights; undefined with no output",
         "disagreement": "descriptive directed member score dispersion, not probability or confidence interval",
         "errors": "directed score minus retrospective label in native units; not calibrated return errors"})
