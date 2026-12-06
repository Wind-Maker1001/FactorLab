"""Prepare bounded P22-03 historical research inputs, without fitting models."""
from __future__ import annotations

import argparse
import json
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd

BINDINGS = {
    "gate": {"root_key": "gate", "version": "df85bdfacc731debd7801fb89a2de1aa993bc35baffaffc71848fffc424590e8", "symbol": "GATE__BTC_USDT"},
    "bitget": {"root_key": "bitget", "version": "8cb44525122304fc062cea330a971ef9be1262d8921e02aa8b78423b0c04084d", "symbol": "BITGET__BTCUSDT"},
    "binance": {"root_key": "binance", "version": "d24299b8dd75f0b731db8a20225d3aeee1089e9aa2230e7e82ea3c7017f8ef6a", "symbol": "BTCUSDT"},
}
START = pd.Timestamp("2026-09-07T00:00:00Z")
END = pd.Timestamp("2026-12-06T00:00:00Z")
CONTROLS = ["relative_price", "historical_volatility", "log_quote_turnover", "common_market_return"]


def read_bound(root: Path, binding: dict, kind: str) -> tuple[pd.DataFrame, list[dict]]:
    source = json.loads((root / "versions" / f"{binding['version']}.json").read_text())
    parts = [v for k, v in source["partitions"].items()
             if k.startswith(f"{binding['symbol']}/{kind}/")
             and pd.Timestamp(v["last"]) >= START and pd.Timestamp(v["first"]) < END]
    data = pd.concat([pd.read_parquet(root / p["path"]) for p in parts], ignore_index=True)
    time = "open_time" if kind == "bars_1h" else "funding_time"
    data[time] = pd.to_datetime(data[time], utc=True)
    data = data.loc[(data[time] >= START) & (data[time] < END)].sort_values(time)
    return data, [{"path": p["path"], "sha256": p["sha256"], "rows": p["rows"]} for p in parts]


def prepare_r1(roots: dict[str, Path], output: Path) -> tuple[list[dict], dict]:
    grid = pd.date_range(START, END, freq="h")
    close, volume, funding, bindings = {}, {}, {}, {}
    for venue, binding in BINDINGS.items():
        bars, bar_parts = read_bound(roots[venue], binding, "bars_1h")
        rates, rate_parts = read_bound(roots[venue], binding, "funding")
        completed = pd.DatetimeIndex(bars.open_time) + pd.Timedelta(hours=1)
        close[venue] = pd.Series(bars.close.astype(float).to_numpy(), index=completed).reindex(grid)
        volume[venue] = pd.Series(bars.quote_volume.astype(float).to_numpy(), index=completed).reindex(grid)
        funding[venue] = rates.set_index("funding_time").funding_rate.astype(float)
        bindings[venue] = dict(binding, partitions={"bars_1h": bar_parts, "funding": rate_parts},
                               observed_bars=len(bars), observed_funding=len(rates),
                               settlement_marks=int(rates.mark_price.notna().sum()))
    log_close = pd.DataFrame({v: np.log(s) for v, s in close.items()})
    returns = log_close.diff()
    market = (log_close - log_close.shift(24)).mean(axis=1, skipna=False)
    definitions, samples = [], {}
    for left, right in combinations(BINDINGS, 2):
        pair = f"{left}__{right}"
        shared = pd.concat({"left": funding[left], "right": funding[right]}, axis=1).dropna()
        relative = log_close[left] - log_close[right]
        vol = (returns[left].rolling(72, min_periods=72).std(ddof=1)
               + returns[right].rolling(72, min_periods=72).std(ddof=1)) / 2
        turnover = pd.concat([volume[v].rolling(24, min_periods=24).sum() for v in (left, right)], axis=1)
        liquidity = np.log(turnover.where(turnover > 0)).mean(axis=1, skipna=False)
        for horizon in (8, 24, 72):
            # Bar endpoint lookup is floor-to-completed-hour, never nearest or forward.
            origin = shared.index.floor("h")
            endpoint = origin + pd.Timedelta(hours=horizon)
            frame = pd.DataFrame({"entity": pair, "time": shared.index,
                "funding_difference": (shared.right-shared.left).to_numpy(),
                "relative_price": relative.reindex(origin).to_numpy(),
                "historical_volatility": vol.reindex(origin).to_numpy(),
                "log_quote_turnover": liquidity.reindex(origin).to_numpy(),
                "common_market_return": market.reindex(origin).to_numpy(),
                "forward_relative_return": relative.reindex(endpoint).to_numpy()-relative.reindex(origin).to_numpy(),
                "forward_own_return": log_close[left].reindex(endpoint).to_numpy()-log_close[left].reindex(origin).to_numpy(),
                "outcome_available_at": endpoint})
            frame["funding_volatility"] = frame.funding_difference * frame.historical_volatility
            variables = ["forward_relative_return", "forward_own_return", "funding_difference", *CONTROLS]
            missing = frame[variables].isna()
            frame["exclusion_reason"] = missing.apply(lambda row: ";".join(row.index[row]), axis=1)
            key = f"r1_{pair}_{horizon}h"
            # Retain the full candidate table alongside the common nested sample.
            frame.to_parquet(output / f"{key}_candidates.parquet", index=False)
            eligible = frame.loc[~missing.any(axis=1)].drop(columns="exclusion_reason")
            eligible.to_parquet(output / f"{key}.parquet", index=False)
            samples[key] = {"candidates": len(frame), "eligible": len(eligible),
                "excluded_by_variable": {k: int(v) for k, v in missing.sum().items()},
                "calendar": [t.isoformat() for t in shared.index],
                "left_only_events": len(funding[left].index.difference(funding[right].index)),
                "right_only_events": len(funding[right].index.difference(funding[left].index))}
            for model, regressors in (("single", ["funding_difference"]),
                                      ("conditional", ["funding_difference", *CONTROLS])):
                definitions.append({"id": f"{key}_{model}", "method": "ols", "input": f"{key}.parquet",
                    "design": {"y": "forward_relative_return", "x": regressors,
                        "entity": "entity", "time": "time", "calendar": samples[key]["calendar"],
                        "identity": {"study": "P22-03", "pair": pair, "horizon_hours": horizon,
                                     "evidence_class": "HISTORICAL_REUSE", "price_basis": "RAW_USDT"},
                        "units": {"forward_relative_return": "log_return_fraction", "forward_own_return": "log_return_fraction",
                                  "funding_difference": "settlement_rate_fraction", "relative_price": "log_price_ratio",
                                  "historical_volatility": "hourly_log_return_standard_deviation",
                                  "log_quote_turnover": "log_USDT_24h_turnover", "common_market_return": "24h_log_return_fraction",
                                  "funding_volatility": "settlement_rate_fraction_times_hourly_log_return_standard_deviation"},
                        "currency": "USDT", "availability": {}, "point_in_time": "historical_publication_unknown",
                        "outcome_available_at": "outcome_available_at",
                        "purpose": "association", "windows": {"start": START.isoformat(), "end_exclusive": END.isoformat()},
                        "missing_reasons": {v: "unavailable_historical_control_or_endpoint:"+v for v in variables}},
                    "options": {"covariance": "HAC", "hac_lags": 9},
                    "family": "r1_conditional" if model == "conditional" else "r1_nested_reference",
                    "primary_coefficient": "funding_difference"})
            conditional = definitions[-1]
            definitions.append({"id": f"{key}_own_conditional", "method": "ols", "input": conditional["input"],
                "design": {**conditional["design"], "y": "forward_own_return"},
                "options": conditional["options"], "family": "r1_own_conditional",
                "primary_coefficient": "funding_difference"})
            if horizon == 24:
                definitions.append({"id": f"{key}_volatility_interaction", "method": "ols", "input": conditional["input"],
                    "design": {**conditional["design"], "x": [*conditional["design"]["x"], "funding_volatility"]},
                    "options": conditional["options"], "family": "r1_descriptive_interaction",
                    "primary_coefficient": "funding_volatility", "inference": "descriptive_only"})
            definitions.append({"id": f"{key}_conditional_rolling", "method": "rolling",
                "input": conditional["input"], "design": conditional["design"],
                "options": {"window": 60, "min_observations": 60, "covariance": "HAC", "hac_lags": 9},
                "evidence_class": "HISTORICAL_REUSE", "inference": "coefficient_path_only"})
    return definitions, {"bindings": bindings, "samples": samples}


def prepare_r3(output: Path) -> list[dict]:
    # This is a supplied artificial session clock, not an inferred exchange calendar.
    sessions = pd.date_range("2020-01-01", periods=260, freq="D", tz="UTC")
    calendar = pd.DataFrame({"session": sessions, "open": sessions + pd.Timedelta(hours=14),
                             "close": sessions + pd.Timedelta(hours=21)})
    calendar.to_parquet(output / "r3_controlled_calendar.parquet", index=False)
    t = np.arange(len(sessions), dtype=float)
    market = 0.004*np.sin(t*0.31) + 0.003*np.cos(t*0.17)
    rows, events = [], []
    for i in range(12):
        issuer = f"SYNTHETIC_{i:02d}"
        origin = 160 + i*6
        outcome = (0.7+0.04*i)*market + 0.001*np.sin(t*(0.43+0.007*i))
        outcome[origin-1:origin+2] += 0.002
        rows.extend({"issuer": issuer, "session": session, "return": float(r), "market_return": float(m)}
                    for session, r, m in zip(sessions, outcome, market, strict=True))
        hour = (12, 16, 22)[i % 3]
        events.append({"event_id": f"CONTROLLED_{i:02d}", "issuer": issuer,
            "announced_at": sessions[origin]+pd.Timedelta(hours=hour), "time_precision": "timestamp",
            "announcement_type": "earnings_first_announcement"})
    events.extend([
        {"event_id": "CONTROLLED_OVERLAP", "issuer": "SYNTHETIC_00",
         "announced_at": sessions[161]+pd.Timedelta(hours=12), "time_precision": "timestamp",
         "announcement_type": "earnings_first_announcement"},
        {"event_id": "CONTROLLED_UNKNOWN_TIME", "issuer": "SYNTHETIC_01",
         "announced_at": sessions[170], "time_precision": "date",
         "announcement_type": "sec_accession_available"}])
    pd.DataFrame(rows).to_parquet(output / "r3_controlled_returns.parquet", index=False)
    pd.DataFrame(events).to_parquet(output / "r3_controlled_events.parquet", index=False)
    return [{"id": f"r3_controlled_{model}", "method": "event",
        "inputs": {"data": "r3_controlled_returns.parquet", "events": "r3_controlled_events.parquet",
                   "calendar": "r3_controlled_calendar.parquet"},
        "evidence_class": "CONTROLLED_SYNTHETIC_NOT_FINANCIAL_EVIDENCE",
        "options": {"model": model, "estimation_window": [-120,-21], "event_window": [-1,1],
                    "min_estimation_observations": 60, "unknown_time_policy": "exclude", "hac_lags": 5,
                    "min_event_blocks": 10, "confidence_level": 0.95}}
        for model in ("market_adjusted", "market_model")]


def prepare(roots: dict[str, Path], output: Path, protocol_path: Path) -> None:
    protocol = json.loads(protocol_path.read_text())
    if protocol["status"] != "FROZEN_BEFORE_P22_03_FITTING":
        raise ValueError("Preparation requires the frozen protocol")
    output.mkdir(parents=True, exist_ok=False)
    definitions, evidence = prepare_r1(roots, output)
    definitions.extend(prepare_r3(output))
    families = {}
    for definition in definitions:
        family = definition.get("family", "engineering_" + definition["method"])
        families.setdefault(family, []).append(definition["id"])
    tasks = []
    for definition in definitions:
        name = definition["id"]
        family = definition.get("family", "engineering_" + definition["method"])
        task_definition = {"schema_version": 1, "method": definition["method"],
            "qualification": definition.get("evidence_class", "CONDITIONAL_HISTORICAL_ASSOCIATION_HISTORICAL_REUSE"),
            "hypotheses": [name], "family": families[family], "options": definition["options"]}
        task_definition['inference'] = definition.get('inference', 'frozen_family_test')
        task_definition['primary_coefficient'] = definition.get('primary_coefficient')
        task_definition['protocol'] = protocol
        task_definition['preparation_audit'] = evidence if definition['method'] != 'event' else {'source': 'controlled_synthetic'}
        if "design" in definition:
            task_definition["design"] = definition["design"]
        (output / f"{name}_definition.json").write_text(json.dumps(task_definition, indent=2), encoding="utf-8")
        inputs = {"definition": f"{name}_definition.json", **definition.get("inputs", {"data": definition.get("input")})}
        if definition['method'] != 'event':
            inputs['audit'] = Path(inputs['data']).stem + '_candidates.parquet'
        tasks.append({"id": name, "method": definition["method"], "inputs": inputs})
    manifest = {"study": "P22-03", "protocol": protocol, "tasks": tasks,
                "source_roots": {k: str(v) for k, v in roots.items()},
                "definitions": definitions, "preparation": evidence,
                "R2": protocol["R2"], "fits_executed": 0}
    (output / "definitions.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def inspect_sources(roots: list[Path]) -> dict:
    result = {}
    for root in roots:
        version = (root / "LATEST").read_text().strip()
        source = json.loads((root / "versions" / f"{version}.json").read_text())
        entry = {key: source.get(key) for key in ("coverage", "source_identity")}
        entry.update(version=version, symbols=list(source.get("symbols", {})))
        entry["schemas"] = {}
        for kind in ("bars_1h", "funding"):
            partitions = [v for k, v in source.get("partitions", {}).items() if f"/{kind}/" in k]
            if partitions:
                frame = pd.read_parquet(root / partitions[0]["path"])
                entry["schemas"][kind] = {"columns": frame.columns.tolist(), "first": frame.iloc[:1].to_dict("records")}
        result[str(root)] = entry
    return result


def main() -> None:
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--inspect", type=Path, nargs="+")
    parser.add_argument("--gate", type=Path)
    parser.add_argument("--bitget", type=Path)
    parser.add_argument("--binance", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--protocol", type=Path)
    args = parser.parse_args()
    if args.inspect:
        print(json.dumps(inspect_sources(args.inspect), indent=2, default=str))
    else:
        if not all((args.gate, args.bitget, args.binance, args.output, args.protocol)):
            parser.error("preparation requires --gate --bitget --binance --output --protocol")
        prepare({name: getattr(args, name) for name in BINDINGS}, args.output, args.protocol)
        print(json.dumps({"output": str(args.output), "fits_executed": 0}))


if __name__ == "__main__":
    main()
