"""Trading-session event studies with joint calendar-time influence inference."""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import t
import statsmodels.api as sm
from statsmodels.stats.sandwich_covariance import cov_hac


def _aware(value):
    stamp = pd.Timestamp(value)
    if pd.isna(stamp) or stamp.tzinfo is None:
        raise ValueError("announcement and session timestamps must be timezone aware")
    return stamp.tz_convert("UTC")


def run_event_study(
    returns, events, calendar, *, model="market_model",
    estimation_window=(-120, -21), event_window=(-1, 1),
    min_estimation_observations=60, unknown_time_policy="exclude",
    hac_lags=5, min_event_blocks=10, confidence_level=0.95,
):
    """Estimate simple-return AR/CAR and equally weighted AAR/CAAR.

    Records: returns = issuer/session/return/market_return; calendar =
    session/open/close; events = event_id/issuer/announced_at/time_precision/
    announcement_type. Precision is timestamp or date. Announcement type is
    earnings_first_announcement or sec_accession_available; the latter never
    establishes first public earnings disclosure. Date-only designs require
    unknown_time_policy='next_session' and are explicitly degraded.

    Calendar HAC operates on joint daily influence scores, including historical
    market-model fitting error. The declared lag must cover plausible residual
    dependence; inference is associational and conditional on supplied dates.
    """
    if model not in {"market_model", "market_adjusted"}:
        raise ValueError("unsupported event model")
    if unknown_time_policy not in {"exclude", "next_session"}:
        raise ValueError("unsupported unknown_time_policy")
    a, b = estimation_window
    c, d = event_window
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in (a,b,c,d,hac_lags,min_event_blocks,min_estimation_observations)):
        raise ValueError("windows and sample thresholds must be integers")
    if not a <= b < c <= d or b >= 0 or hac_lags < d-c or min_event_blocks < 2 or min_estimation_observations < 3 or not 0 < confidence_level < 1:
        raise ValueError("invalid disjoint windows or inference configuration")
    cal = pd.DataFrame(calendar).copy()
    ret = pd.DataFrame(returns).copy()
    ev = pd.DataFrame(events).copy()
    for frame, columns in ((cal, ("session","open","close")), (ret,("issuer","session","return","market_return")), (ev,("event_id","issuer","announced_at","time_precision","announcement_type"))):
        if not set(columns).issubset(frame.columns):
            raise ValueError(f"missing required columns: {columns}")
        if frame[list(columns)].isna().any().any() and frame is not ret:
            raise ValueError("calendar and event identities/timestamps cannot be missing")
    if cal.empty or cal.session.duplicated().any() or ret.duplicated(["issuer","session"]).any() or ev.event_id.duplicated().any():
        raise ValueError("empty calendar or duplicate input identities")
    if ret[["issuer","session"]].isna().any().any():
        raise ValueError("return identities cannot be missing")
    cal["local_date"] = cal.open.map(lambda value: pd.Timestamp(value).date())
    cal["local_close"] = cal.close.map(pd.Timestamp)
    cal["open"] = cal.open.map(_aware)
    cal["close"] = cal.close.map(_aware)
    cal = cal.sort_values("open").reset_index(drop=True)
    if (cal.open >= cal.close).any() or any(cal.close.iloc[i] >= cal.open.iloc[i+1] for i in range(len(cal)-1)):
        raise ValueError("sessions must be strictly ordered and nonoverlapping")
    if not ret.session.isin(cal.session).all():
        raise ValueError("return session is absent from calendar")
    for column in ("return", "market_return"):
        ret[column] = pd.to_numeric(ret[column], errors="raise")
        if np.isinf(ret[column].to_numpy(dtype=float)).any():
            raise ValueError("infinite returns are invalid")
    if (ret.groupby("session").market_return.nunique() > 1).any():
        raise ValueError("market_return must be common across issuers")
    indexed = ret.set_index(["issuer","session"])
    output, exclusions, fitted = [], [], []
    for row in ev.to_dict("records"):
        identity = {"event_id": str(row["event_id"]), "issuer": str(row["issuer"])}
        if row["announcement_type"] not in {"earnings_first_announcement", "sec_accession_available"}:
            raise ValueError("announcement_type must identify first disclosure or SEC availability")
        precision = row["time_precision"]
        if precision not in {"timestamp", "date"}:
            raise ValueError("time_precision must be timestamp or date")
        degraded = precision == "date"
        if degraded:
            if unknown_time_policy == "exclude":
                exclusions.append({**identity, "reason": "unknown_announcement_time"})
                continue
            day = pd.Timestamp(row["announced_at"]).date()
            candidates = np.flatnonzero((cal.local_date > day).to_numpy()).tolist()
            classification = "unknown"
        else:
            stamp = _aware(row["announced_at"])
            candidates = np.flatnonzero((cal.close > stamp).to_numpy()).tolist()
            classification = "pre" if candidates and stamp < cal.open.iloc[candidates[0]] else "intra"
            previous = cal[cal.close <= stamp]
            if not previous.empty and candidates:
                local = previous.local_close.iloc[-1]
                if stamp.tz_convert(local.tzinfo).date() == local.date():
                    classification = "after"
        if not candidates:
            exclusions.append({**identity, "reason": "no_following_session"})
            continue
        center = candidates[0]
        if (model == "market_model" and center+a < 0) or center+c < 0 or center+d >= len(cal):
            exclusions.append({**identity, "reason": "window_outside_calendar"})
            continue
        ei = np.arange(center+a, center+b+1) if model == "market_model" else np.array([], dtype=int)
        wi = np.arange(center+c, center+d+1)
        keys = pd.MultiIndex.from_product([[row["issuer"]], cal.session.iloc[np.r_[ei,wi]]])
        data = indexed.reindex(keys)[["return","market_return"]].to_numpy(dtype=float)
        train, test = data[:len(ei)], data[len(ei):]
        valid = np.isfinite(train).all(axis=1)
        dropped = int((~valid).sum())
        if not np.isfinite(test).all():
            exclusions.append({**identity, "reason": "missing_event_returns"})
            continue
        if model == "market_model" and valid.sum() < min_estimation_observations:
            exclusions.append({**identity, "reason": "insufficient_estimation_returns", "missing_estimation_observations": dropped})
            continue
        if model == "market_model":
            x = sm.add_constant(train[valid,1], has_constant="add")
            z = sm.add_constant(test[:,1], has_constant="add")
            if np.linalg.matrix_rank(x) != 2:
                exclusions.append({**identity, "reason": "rank_deficient_market_model"})
                continue
            fit = sm.OLS(train[valid,0], x).fit()
            ar = test[:,0] - z @ fit.params
            residual = fit.resid
            inverse = np.linalg.inv(x.T @ x)
            parameters = {"alpha": float(fit.params[0]), "beta": float(fit.params[1])}
        else:
            ar = test[:,0] - test[:,1]
            x = z = residual = inverse = None
            parameters = {"alpha": 0.0, "beta": 1.0}
        output.append({**identity, "announcement_type": row["announcement_type"], "announced_at": str(row["announced_at"]), "time_precision": precision, "timing": classification, "degraded_timing": degraded, "event_session": str(cal.session.iloc[center]), "estimation_observations": int(valid.sum()), "missing_estimation_observations": dropped, "parameters": parameters, "ar": [{"relative_session": int(k), "session": str(cal.session.iloc[j]), "ar": float(v)} for k,j,v in zip(range(c,d+1),wi,ar)], "car": float(ar.sum())})
        fitted.append((ei[valid],wi,x,z,residual,inverse,ar))
    n = len(output)
    aggregate = {"event_count": n, "issuer_count": len({r["issuer"] for r in output}), "aar": [], "caar": None}
    reasons = []
    if not n:
        reasons.append("no_eligible_events")
    # Connected event windows within the HAC horizon are one event block.
    blocks, last = 0, -10**12
    for _,wi,*_ in sorted(fitted, key=lambda item: item[1][0]):
        if int(wi[0]) > last + hac_lags:
            blocks += 1
        last = max(last, int(wi[-1]))
    if blocks < min_event_blocks:
        reasons.append("few_independent_event_blocks")
    inference = {"method": "joint_calendar_hac_influence", "hac_lags": hac_lags, "event_blocks": blocks, "eligible": not reasons, "reasons": reasons, "car_standard_error": None, "car_confidence_interval": None, "car_p_value": None}
    if n:
        ars = np.array([[v["ar"] for v in r["ar"]] for r in output])
        means = ars.mean(axis=0)
        aggregate["caar"] = float(means.sum())
        for j,k in enumerate(range(c,d+1)):
            aggregate["aar"].append({"relative_session": k, "aar": float(means[j]), "caar": float(means[:j+1].sum())})
        if not reasons:
            scores = np.zeros(len(cal))
            for ei,wi,x,z,residual,inverse,ar in fitted:
                # Sum before HAC to retain cross-event covariance on shared dates.
                np.add.at(scores, wi, (ar-means)/n)
                if inverse is not None:
                    np.add.at(scores, ei, -(x @ inverse @ z.sum(axis=0))*residual/n)
            intercept = sm.OLS(scores, np.ones((len(scores),1))).fit()
            variance = float(cov_hac(intercept, nlags=hac_lags, use_correction=False)[0,0] * len(scores)**2)
            se = float(np.sqrt(variance))
            if se == 0:
                inference["eligible"] = False
                inference["reasons"].append("zero_influence_variance")
            else:
                critical = float(t.ppf((1+confidence_level)/2, blocks-1))
                car = aggregate["caar"]
                inference.update(car_standard_error=se, car_confidence_interval=[car-critical*se, car+critical*se], car_p_value=float(2*t.sf(abs(car/se), blocks-1)))
    return {"model": model, "estimation_window": list(estimation_window), "event_window": list(event_window), "events": output, "aggregate": aggregate, "inference": inference, "exclusions": exclusions, "eligibility": "QUALIFIED" if inference["eligible"] else "DATA_LIMITED", "limitations": ["Associational event study; no causal identification or multiplicity adjustment.", "Calendar HAC assumes weak dependence within the declared lag horizon; repeated-issuer dependence beyond that horizon is not resolved.", "Event-block count and Student-t intervals are asymptotic safeguards, not finite-sample guarantees.", "SEC accession availability is not evidence of first earnings announcement.", "Date-only next-session mapping is degraded timing, not precise announcement identification.", "Overlapping announcements are retained with joint covariance, not separately identified announcement effects.", "Supplied returns and event provenance require independent point-in-time and return-basis qualification."]}
