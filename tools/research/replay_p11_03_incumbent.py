"""Historical frozen NVDA incumbent replay; not a matched-panel promotion trial."""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))

from factorlab.research.binance_perpetual import (
    load_binance_bars_and_funding,
    register_binance_candidate,
    simulate_binance_candidate,
    validate_binance_config,
    validate_funding_coverage,
)


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=REPO / "configs/research/p8_s02_f01_binance_nvda_frozen.json")
    parser.add_argument("--data-dir", type=Path, default=Path("D:/Code/p8-s02-f01-real-run-v2/data"))
    parser.add_argument("--output", type=Path, default=Path("D:/Code/FactorLab-local/evidence/p11-03-incumbent-20261129"))
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    policy = validate_binance_config(config)
    candidate, compatibility = register_binance_candidate(config["champion"], args.config.parent, config["common"])
    bars_path = args.data_dir / Path(config["data"]["bars"]).name
    funding_path = args.data_dir / Path(config["data"]["funding"]).name
    bars_payload, funding_payload = bars_path.read_bytes(), funding_path.read_bytes()
    hashes = {"bars": hashlib.sha256(bars_payload).hexdigest(), "funding": hashlib.sha256(funding_payload).hexdigest()}
    if hashes["bars"] != config["data"]["sha256"] or hashes["funding"] != config["data"]["funding_sha256"]:
        raise ValueError("Historical audited input does not match frozen config hashes")
    bars, funding = load_binance_bars_and_funding(bars_payload, funding_payload, symbol=config["common"]["symbol"])
    coverage = validate_funding_coverage(bars, funding)
    args.output.mkdir(parents=True, exist_ok=False)
    summary = {
        "script": str(Path(__file__).resolve()),
        "config": str(args.config.resolve()),
        "bars": str(bars_path), "funding": str(funding_path), "input_sha256": hashes,
        "panel_comparability": "not_matched_panel",
        "promotion_statistics_eligible": False,
        "reason": "Historical single-asset NVDA audited sample is not the BTC three-asset panel; no matched-panel promotion inference.",
        "sample_use": "HISTORICAL_REUSE_PSEUDO_OOS",
        "sample_start": bars[0]["time"], "sample_end": bars[-1]["time"],
        "sample_design": "Full audited timeline; no reserved OOS, no warmup or training split; frozen fixed-grid parameters.",
        "candidate": candidate, "compatibility": compatibility, "funding_coverage": coverage,
        "risk_balance_usdt": config["common"]["initial_cash"],
        "hypothetical_portfolio": {"total_usdt": 10000, "incumbent_risk_balance_usdt": 10, "idle_capital_usdt": 9990,
            "note": "Only the original 10 USDT is at risk; 9990 USDT stays idle, with zero assumed idle yield. No strategy scaling."},
        "cost_stress": "2x fee_bps and slippage_bps; historical funding unchanged; all other common settings unchanged.",
        "runs": {},
    }
    for name, multiplier in (("baseline", 1), ("cost_2x", 2)):
        common = deepcopy(config["common"])
        common["fee_bps"] *= multiplier
        common["slippage_bps"] *= multiplier
        result = simulate_binance_candidate(
            candidate, source_path=Path(candidate["strategy"]["file"]),
            stage_bars=bars, warmup_bars=[], train_bars=[], funding_events=funding,
            common=common, policy=policy,
        )
        run_dir = args.output / name
        run_dir.mkdir()
        for key in ("nav", "hourly", "trades"):
            result[key].to_csv(run_dir / f"{key}.csv", index=False)
        payload = {"common": common, "metrics": result["metrics"], "telemetry": result["telemetry"]}
        write_json(run_dir / "result.json", payload)
        metrics = result["metrics"]
        summary["runs"][name] = dict(payload, hypothetical_10000_portfolio_final_equity_usdt=9990 + metrics["final_equity_usdt"],
            hypothetical_10000_portfolio_net_return=(metrics["final_equity_usdt"] - 10) / 10000)
        print(json.dumps({"run": name, "metrics": metrics}, allow_nan=False), flush=True)
    write_json(args.output / "summary.json", summary)
    print(f"Evidence: {args.output}", flush=True)


if __name__ == "__main__":
    main()
