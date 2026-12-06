"""Controlled engineering fixtures and independent event-study numerics."""
import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

# The event entry point is standalone and does not need the runner contracts.
_PATH = Path(__file__).parents[2] / "src/factorlab/research/financial_econometrics/events.py"
_SPEC = importlib.util.spec_from_file_location("financial_econometrics_events", _PATH)
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)
run_event_study = _MODULE.run_event_study


def fixture_data(n=240, issuers=3):
    rng = np.random.default_rng(761)
    days = pd.bdate_range("2024-01-02", periods=n)
    calendar = [{"session": day.date().isoformat(), "open": day.tz_localize("America/New_York")+pd.Timedelta(hours=9, minutes=30), "close": day.tz_localize("America/New_York")+pd.Timedelta(hours=16)} for day in days]
    market = rng.normal(0, .01, n)
    common = rng.normal(0, .003, n)
    returns = [{"issuer": f"I{k}", "session": cal["session"], "return": .0003+(.7+k*.2)*market[i]+common[i]+rng.normal(0,.002), "market_return": market[i]} for k in range(issuers) for i,cal in enumerate(calendar)]
    events = [{"event_id": f"E{k}-{i}", "issuer": f"I{k}", "announced_at": calendar[i]["open"]+pd.Timedelta(hours=1), "time_precision": "timestamp", "announcement_type": "earnings_first_announcement"} for i in range(40,n-2,15) for k in range(issuers)]
    return returns, events, calendar


def run(returns, events, calendar, **kwargs):
    options = dict(estimation_window=(-30,-6), event_window=(-1,1), min_estimation_observations=20, hac_lags=2, min_event_blocks=5)
    options.update(kwargs)
    return run_event_study(returns, events, calendar, **options)


def test_market_model_independent_closed_form():
    returns, events, calendar = fixture_data()
    result = run(returns, events[:1], calendar)
    rows = pd.DataFrame(returns).query("issuer == 'I0'")
    estimation = rows.iloc[10:35]
    x = estimation.market_return.to_numpy()
    y = estimation["return"].to_numpy()
    beta = ((x-x.mean())*(y-y.mean())).sum()/((x-x.mean())**2).sum()
    alpha = y.mean()-beta*x.mean()
    window = rows.iloc[39:42]
    ar = window["return"].to_numpy()-alpha-beta*window.market_return.to_numpy()
    event = result["events"][0]
    assert event["parameters"] == pytest.approx(dict(alpha=alpha,beta=beta))
    assert [r["ar"] for r in event["ar"]] == pytest.approx(ar)
    assert event["car"] == pytest.approx(ar.sum())
    assert result["inference"]["car_p_value"] is None
    json.dumps(result, allow_nan=False)


def test_controlled_multi_issuer_calendar_hac_closed_form():
    returns, events, calendar = fixture_data()
    result = run(returns, events, calendar)
    assert result["inference"]["eligible"]
    n = len(events)
    means = np.mean([[r["ar"] for r in e["ar"]] for e in result["events"]],axis=0)
    scores = np.zeros(len(calendar))
    frame = pd.DataFrame(returns)
    for event, fitted in zip(events,result["events"]):
        rows = frame[frame.issuer == event["issuer"]].reset_index(drop=True)
        center = next(i for i,c in enumerate(calendar) if c["session"] == fitted["event_session"])
        indices = np.arange(center-30,center-5)
        x = np.column_stack([np.ones(len(indices)),rows.market_return.iloc[indices]])
        y = rows["return"].iloc[indices].to_numpy()
        beta = np.linalg.solve(x.T@x,x.T@y)
        z = np.column_stack([np.ones(3),rows.market_return.iloc[center-1:center+2]])
        residual = y-x@beta
        scores[center-1:center+2] += (np.array([r["ar"] for r in fitted["ar"]])-means)/n
        scores[indices] -= x@np.linalg.solve(x.T@x,z.sum(axis=0))*residual/n
    scores -= scores.mean()
    variance = scores@scores + sum(2*(1-lag/3)*(scores[lag:]@scores[:-lag]) for lag in (1,2))
    assert result["inference"]["car_standard_error"] == pytest.approx(np.sqrt(variance), rel=1e-10)
    assert result["aggregate"]["caar"] == pytest.approx(means.sum())
    assert result["aggregate"]["issuer_count"] == 3
    json.dumps(result,allow_nan=False)


def test_market_adjusted_and_duplicate_issuer_common_date_no_false_precision():
    returns, events, calendar = fixture_data()
    result = run(returns, events[:3], calendar, model="market_adjusted")
    assert result["inference"]["event_blocks"] == 1
    assert result["inference"]["car_standard_error"] is None
    row = result["events"][0]
    data = pd.DataFrame(returns).query("issuer == 'I0'").iloc[39:42]
    assert row["car"] == pytest.approx((data["return"]-data.market_return).sum())
    repeated = [dict(events[0],event_id=f"repeat-{i}") for i in range(30)]
    result = run(returns,repeated,calendar)
    assert result["inference"]["event_blocks"] == 1
    assert not result["inference"]["eligible"]


def test_session_mapping_and_disclosure_semantics():
    returns, events, calendar = fixture_data()
    base = events[0]
    cases = [(calendar[40]["open"]-pd.Timedelta(minutes=1),"pre",40), (calendar[40]["open"],"intra",40), (calendar[40]["close"],"after",41)]
    for stamp,timing,index in cases:
        event = dict(base,announced_at=stamp,announcement_type="sec_accession_available")
        result = run(returns,[event],calendar)["events"][0]
        assert result["timing"] == timing
        assert result["event_session"] == calendar[index]["session"]
        assert result["announcement_type"] == "sec_accession_available"
    event = dict(base,announced_at=calendar[40]["session"],time_precision="date")
    assert run(returns,[event],calendar)["exclusions"][0]["reason"] == "unknown_announcement_time"
    result = run(returns,[event],calendar,unknown_time_policy="next_session")["events"][0]
    assert result["degraded_timing"] and result["timing"] == "unknown"
    assert result["event_session"] == calendar[41]["session"]
    with pytest.raises(ValueError,match="timezone aware"):
        run(returns,[dict(base,announced_at="2024-02-27 10:00")],calendar)


def test_missing_observations_are_explicit_and_no_window_overlap():
    returns, events, calendar = fixture_data()
    rows = [dict(r) for r in returns]
    rows[10]["return"] = None
    result = run(rows,events[:1],calendar)
    assert result["events"][0]["missing_estimation_observations"] == 1
    rows[40]["return"] = None
    assert run(rows,events[:1],calendar)["exclusions"][0]["reason"] == "missing_event_returns"
    with pytest.raises(ValueError,match="disjoint"):
        run(returns,events,calendar,estimation_window=(-30,0))
    with pytest.raises(ValueError,match="duplicate"):
        run(returns+[returns[0]],events,calendar)


def test_shared_date_duplication_does_not_increase_precision():
    returns, events, calendar = fixture_data(issuers=1)
    original = run(returns,events,calendar)
    duplicate_returns = returns+[dict(r,issuer="COPY") for r in returns]
    duplicate_events = events+[dict(e,issuer="COPY",event_id=e["event_id"]+"copy") for e in events]
    duplicate = run(duplicate_returns,duplicate_events,calendar)
    assert duplicate["inference"]["car_standard_error"] == pytest.approx(original["inference"]["car_standard_error"])
    assert duplicate["aggregate"]["caar"] == pytest.approx(original["aggregate"]["caar"])


def test_rank_and_estimation_missing_exclusions_and_adjusted_no_fit():
    returns, events, calendar = fixture_data()
    missing = [dict(r, **{"return": None}) if r["issuer"] == "I0" and calendar[10]["session"] <= r["session"] <= calendar[34]["session"] else r for r in returns]
    assert run(missing,events[:1],calendar)["exclusions"][0]["reason"] == "insufficient_estimation_returns"
    adjusted = run(missing,events[:1],calendar,model="market_adjusted")
    assert adjusted["events"][0]["estimation_observations"] == 0
    flat = [dict(r,market_return=0.0) for r in returns]
    assert run(flat,events[:1],calendar)["exclusions"][0]["reason"] == "rank_deficient_market_model"


def test_market_adjusted_near_calendar_start_needs_only_event_returns():
    returns, events, calendar = fixture_data(issuers=1)
    event = dict(events[0], announced_at=calendar[5]['open'] + pd.Timedelta(hours=1))
    result = run(returns, [event], calendar, model='market_adjusted')
    assert result['exclusions'] == []
    accepted = result['events'][0]
    assert accepted['estimation_observations'] == 0
    expected = [r['return'] - r['market_return'] for r in returns[4:7]]
    assert [r['ar'] for r in accepted['ar']] == pytest.approx(expected)
    assert accepted['car'] == pytest.approx(sum(expected))
    assert run(returns, [event], calendar)['exclusions'][0]['reason'] == 'window_outside_calendar'


def test_future_returns_do_not_change_historical_fit():
    returns, events, calendar = fixture_data()
    first = run(returns,events[:1],calendar)
    changed = [dict(r,**{"return": r["return"]+10}) if r["session"] > calendar[41]["session"] else r for r in returns]
    assert run(changed,events[:1],calendar)["events"] == first["events"]
