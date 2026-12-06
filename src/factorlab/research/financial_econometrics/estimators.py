"""Research estimators backed by statsmodels and linearmodels."""
from __future__ import annotations
from dataclasses import asdict, replace
import numpy as np
import pandas as pd
from factorlab.metrics.robustness import RobustnessOptions, holm_adjust, mean_uncertainty
from .contract import clean_json, failure_result, prepare_sample, result_from_fit


def _ols(frame, design, *, intercept=True):
    import statsmodels.api as sm
    x = frame[list(design.x)]
    if intercept:
        x = sm.add_constant(x, has_constant="add")
    weights = np.ones(len(frame)) if not design.weights else frame[design.weights].to_numpy()
    weighted = x.to_numpy() * np.sqrt(weights[:, None])
    if len(frame) <= x.shape[1]:
        return None, "INSUFFICIENT_RESIDUAL_DF"
    if np.linalg.matrix_rank(weighted) < x.shape[1]:
        return None, "RANK_DEFICIENT"
    model = sm.WLS(frame[design.y], x, weights=weights)
    return model.fit(method="qr"), None


def fit_ols(data, design, *, covariance="HC1", hac_lags=0, confidence_level=0.95):
    """Fit a single series; HAC lags count declared calendar slots, not surviving rows."""
    if covariance not in {"nonrobust", "HC0", "HC1", "HC2", "HC3", "HAC"}:
        raise ValueError("unsupported covariance")
    if type(hac_lags) is not int or hac_lags < 0 or not 0 < confidence_level < 1:
        raise ValueError("invalid HAC lags or confidence level")
    frame, sample = prepare_sample(data, design)
    if frame[design.time].duplicated().any():
        raise ValueError("fit_ols requires one observation per calendar slot; select one entity")
    fit, failure = _ols(frame, design)
    if failure:
        return failure_result("ols", failure, sample=sample, design=design)
    if covariance == "HAC":
        from statsmodels.stats.sandwich_covariance import cov_hac_simple
        calendar = pd.DatetimeIndex(pd.to_datetime(design.calendar, utc=True))
        if hac_lags >= len(calendar):
            raise ValueError("HAC lags must be shorter than declared calendar")
        scores = np.zeros((len(calendar), len(fit.params)))
        slots = calendar.get_indexer(frame[design.time])
        scores[slots] = fit.model.wexog * np.asarray(fit.wresid)[:, None]
        robust = fit.get_robustcov_results(cov_type="HAC", maxlags=hac_lags, use_correction=False, use_t=False)
        robust.cov_params_default = cov_hac_simple((scores, np.asarray(fit.normalized_cov_params)), nlags=hac_lags, use_correction=False)
        fit = robust
    elif covariance != "nonrobust":
        fit = fit.get_robustcov_results(cov_type=covariance, use_t=False)
    names = ["const", *design.x]
    result = result_from_fit("ols", fit, names, design, sample)
    ci = np.asarray(fit.conf_int(alpha=1 - confidence_level))
    for i, name in enumerate(names):
        result["coefficients"][name].update(ci_lower=clean_json(ci[i, 0]), ci_upper=clean_json(ci[i, 1]))
    from statsmodels.stats.diagnostic import breaks_cusumolsresid, het_breuschpagan
    from statsmodels.stats.stattools import durbin_watson
    residual = np.asarray(fit.resid)
    variance = float(residual @ residual)
    diagnostics = {"residual_sum_squares": variance, "residual_degrees_of_freedom": int(fit.df_resid)}
    if variance > 0:
        stat, p, critical = breaks_cusumolsresid(np.asarray(fit.wresid), ddof=len(names))
        diagnostics.update(cusum_statistic=stat,
            cusum_p_value=p if covariance == 'nonrobust' else None,
            cusum_critical_values=critical if covariance == 'nonrobust' else None,
            cusum_qualification='IID_WHITENED_ERRORS_REQUIRED' if covariance == 'nonrobust' else
                'DESCRIPTIVE_ONLY_HETEROSKEDASTICITY_OR_SERIAL_DEPENDENCE_NOT_CALIBRATED')
        if sample["observations"] == sample["calendar_slots"]:
            diagnostics["durbin_watson"] = durbin_watson(residual)
        else:
            diagnostics["serial_diagnostic_status"] = "GAPPED_CALENDAR_NO_ADJACENCY_COMPRESSION"
        if not design.weights:
            lm, p, _, _ = het_breuschpagan(residual, fit.model.exog)
            diagnostics.update(breusch_pagan_statistic=lm, breusch_pagan_p_value=p)
    else:
        diagnostics["status"] = "DEGENERATE_RESIDUAL_VARIANCE"
    result.update(covariance_type=covariance, hac_lags=hac_lags, confidence_level=confidence_level,
        diagnostics=clean_json(diagnostics), interpretation="conditional_association_not_causal")
    return clean_json(result)


def rolling_ols(data, design, *, window, min_observations=None, covariance="HC1", hac_lags=0):
    """Fixed trailing calendar windows ending at each declared evaluation slot."""
    if type(window) is not int or window < 2:
        raise ValueError("window must be an integer at least two")
    minimum = len(design.x) + 2 if min_observations is None else min_observations
    if type(minimum) is not int or minimum < len(design.x) + 2 or minimum > window:
        raise ValueError("invalid minimum observations")
    calendar = pd.DatetimeIndex(pd.to_datetime(design.calendar, utc=True))
    times = pd.to_datetime(data[design.time], utc=True)
    rows = []
    for end in range(window - 1, len(calendar)):
        slots = calendar[end - window + 1:end + 1]
        subset = data.loc[times.isin(slots)]
        local = replace(design, calendar=tuple(t.isoformat() for t in slots),
            windows={**design.windows, "rolling": {"start": slots[0].isoformat(), "end": slots[-1].isoformat(), "slots": window}})
        accepted, sample = prepare_sample(subset, local)
        result = (failure_result("ols", "INSUFFICIENT_WINDOW_OBSERVATIONS", sample=sample, design=local)
            if len(accepted) < minimum else fit_ols(subset, local, covariance=covariance, hac_lags=hac_lags))
        result["window_end"] = slots[-1].isoformat()
        known_columns = list(design.availability.values()) + ([design.outcome_available_at] if design.outcome_available_at else [])
        result['available_at'] = clean_json(max([slots[-1], *[pd.to_datetime(accepted[c], utc=True).max() for c in known_columns if len(accepted)]]))
        result['availability_qualification'] = 'BOUND_TO_OUTCOME_AND_REGRESSOR_TIMES' if design.outcome_available_at else 'OUTCOME_AVAILABILITY_UNVERIFIED_NOT_A_DECISION_TIME_MODEL'
        rows.append(result)
    return {"schema_version": 1, "method": "rolling_ols", "window_slots": window, "windows": rows}


def fit_fama_macbeth(data, design, *, options=None, regressor_kind="characteristics"):
    """Cross-sectional fits and calendar-preserving mean coefficient inference."""
    options = options or RobustnessOptions()
    if regressor_kind not in {"characteristics", "estimated_beta"}:
        raise ValueError("unknown regressor kind")
    if design.entity not in data:
        raise ValueError("Fama–MacBeth requires entity identities")
    if regressor_kind == "estimated_beta":
        if set(design.x) - design.beta_provenance.keys():
            raise ValueError("each estimated beta requires provenance")
        for name in design.x:
            provenance = design.beta_provenance[name]
            if not {"source_identity", "window_start", "window_end", "available_at"} <= provenance.keys():
                raise ValueError("beta provenance requires source, historical window and availability columns")
            for column in ("window_start", "window_end", "available_at"):
                if provenance[column] not in data:
                    raise ValueError("beta provenance must reference row-level columns")
            start, end, available = [pd.to_datetime(data[provenance[c]], utc=True) for c in ("window_start", "window_end", "available_at")]
            decision = pd.to_datetime(data[design.decision_time or design.time], utc=True)
            if not provenance['source_identity']:
                raise ValueError('beta source identity must be nonempty')
            if (start.isna() | end.isna() | available.isna() | decision.isna() | (start > end) | (available < end) | (end >= decision) | (available > decision)).any():
                raise ValueError("beta training windows must be historical and available at decision")
    frame, sample = prepare_sample(data, design)
    names = ["const", *design.x]
    calendar = pd.DatetimeIndex(pd.to_datetime(design.calendar, utc=True))
    coefficients = pd.DataFrame(np.nan, index=calendar, columns=names)
    periods = []
    for time in calendar:
        cross = frame.loc[frame[design.time] == time]
        fit, failure = _ols(cross, design)
        row = {"time": time, "observations": len(cross), "status": failure or "OK"}
        if fit is not None:
            coefficients.loc[time] = np.asarray(fit.params)
            row["coefficients"] = dict(zip(names, np.asarray(fit.params)))
        periods.append(row)
    summaries = {}
    for name in names:
        summaries[name] = mean_uncertainty(coefficients[name].to_numpy(), signal_dates=len(calendar), options=options, identity="fama_macbeth:" + name)
    adjusted = holm_adjust([summaries[n]["hac_p_value"] for n in names], family_size=len(names))
    for name, p in zip(names, adjusted):
        summaries[name]["holm_p_value"] = p
    eligible = all(v["status"] == "OK" for v in summaries.values())
    # The cross-parameter covariance uses the same calendar-preserving sandwich as the means.
    covariance = None
    if eligible:
        from statsmodels.stats.sandwich_covariance import S_hac_simple
        values = coefficients.to_numpy()
        observed = np.isfinite(values)
        count = observed.sum(axis=0)
        scores = np.where(observed, values - np.nanmean(values, axis=0), 0)
        covariance = S_hac_simple(scores, nlags=options.hac_lags) / np.outer(count, count)
    return clean_json({"schema_version": 1, "method": "fama_macbeth", "status": "OK" if eligible else "INFERENCE_SUPPRESSED",
        "coefficients": summaries, "coefficient_order": names, "covariance": covariance,
        "periods": periods, "sample": sample, "regressor_kind": regressor_kind,
        "design": asdict(design), "inference_eligible": eligible,
        "qualification_reasons": (["generated_regressors_standard_errors_not_corrected_for_first_stage_or_weak_identification"] if regressor_kind == "estimated_beta" else []),
        "failures": [p for p in periods if p["status"] != "OK"], "absorbed": [],
        "interpretation": "conditional_association_not_causal"})


def fit_panel(data, design, *, effects="pooled", cluster="entity", min_clusters=30, confidence_level=0.95):
    """Unbalanced pooled or fixed-effects panel with declared cluster qualification."""
    from linearmodels.panel import PanelOLS, PooledOLS
    from linearmodels.panel.utility import AbsorbingEffectError
    from types import SimpleNamespace
    if effects not in {"pooled", "entity", "time", "twoway"} or cluster not in {"entity", "time", "twoway", "none"}:
        raise ValueError("unknown effects or cluster specification")
    if type(min_clusters) is not int or min_clusters < 2 or not 0 < confidence_level < 1:
        raise ValueError("invalid inference qualification")
    if design.entity not in data:
        raise ValueError("panel requires entity identities")
    frame, sample = prepare_sample(data, design)
    if len(frame) <= len(design.x) + 1:
        return failure_result("panel", "INSUFFICIENT_RESIDUAL_DF", sample=sample, design=design)
    # linearmodels accepts timezone-naive datetime time levels.
    frame[design.time] = frame[design.time].dt.tz_localize(None)
    frame = frame.set_index([design.entity, design.time]).sort_index()
    x = frame[list(design.x)].copy()
    x.insert(0, "const", 1.0)
    if np.linalg.matrix_rank(x.to_numpy()) < x.shape[1]:
        return failure_result("panel", "RANK_DEFICIENT", sample=sample, design=design)
    weights = frame[design.weights] if design.weights else None
    counts = {"entity": frame.index.get_level_values(0).nunique(), "time": frame.index.get_level_values(1).nunique()}
    sample.update(entities=counts["entity"], periods=counts["time"], clusters={k: counts[k] for k in counts if cluster in {k, "twoway"}})
    if effects != "pooled" and any(counts[k] < 2 for k in counts if effects in {k, "twoway"}):
        return failure_result("panel", "INSUFFICIENT_EFFECT_GROUPS", sample=sample, design=design)
    model = (PooledOLS(frame[design.y], x, weights=weights, check_rank=True) if effects == "pooled" else
        PanelOLS(frame[design.y], x, weights=weights, entity_effects=effects in {"entity", "twoway"},
            time_effects=effects in {"time", "twoway"}, drop_absorbed=True, check_rank=True))
    if effects != "pooled":
        transformed = model.exog.demean("both" if effects == "twoway" else effects, weights=model.weights).values2d[:, 1:]
        scale = np.linalg.norm(x[list(design.x)].to_numpy(), axis=0)
        tolerance = np.finfo(float).eps * max(transformed.shape) * np.maximum(scale, 1) * 16
        identified = np.linalg.norm(transformed, axis=0) > tolerance
        if not identified.any():
            result = failure_result("panel", "ALL_REGRESSORS_ABSORBED", sample=sample, design=design)
            result["absorbed"] = list(design.x)
            return result
        if np.linalg.matrix_rank(transformed[:, identified]) < int(identified.sum()):
            return failure_result("panel", "RANK_DEFICIENT_AFTER_EFFECTS", sample=sample, design=design)
    kwargs = {"cov_type": "robust"} if cluster == "none" else {"cov_type": "clustered", "cluster_entity": cluster in {"entity", "twoway"}, "cluster_time": cluster in {"time", "twoway"}}
    try:
        fit = model.fit(**kwargs)
    except AbsorbingEffectError as exc:
        return failure_result("panel", "ABSORBED_DESIGN: " + str(exc), sample=sample, design=design)
    except (ValueError, np.linalg.LinAlgError, ZeroDivisionError) as exc:
        return failure_result("panel", "UNIDENTIFIED_DESIGN: " + str(exc), sample=sample, design=design)
    absorbed = [n for n in x if n not in fit.params.index]
    reasons = ["FEW_CLUSTERS:" + k for k, n in sample["clusters"].items() if n < min_clusters]
    if fit.df_resid <= 0:
        reasons.append("INSUFFICIENT_RESIDUAL_DF")
    covariance = fit.cov.to_numpy()
    if not np.isfinite(covariance).all() or np.linalg.eigvalsh(covariance).min() < -np.finfo(float).eps * max(1., np.abs(covariance).max()) * len(covariance) * 16:
        reasons.append("INVALID_COVARIANCE")
    adapter = SimpleNamespace(params=fit.params, bse=fit.std_errors if not reasons else None, pvalues=fit.pvalues if not reasons else None,
        conf_int=lambda: fit.conf_int(level=confidence_level), cov_params=lambda: fit.cov)
    result = result_from_fit("panel", adapter, list(fit.params.index), design, sample, absorbed=absorbed, eligible=not reasons, reasons=reasons)
    result.update(effects=effects, cluster=cluster, min_clusters=min_clusters,
        confidence_level=confidence_level, interpretation="conditional_association_not_causal")
    return result
