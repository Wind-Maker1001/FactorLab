"""Paired lifecycle path evaluation and tail-risk aggregation."""

from dataclasses import asdict
from decimal import Decimal
import json
import os
from pathlib import Path
from time import perf_counter
from typing import Any

import numpy as np
import pandas as pd

from factorlab.compute import chunksize_for_tasks, create_process_pool
from factorlab.experiments.grid_f11_f08_offline import DEFAULT_DEMO_WALLET, DEFAULT_PAPER_FEE_RATE, DEFAULT_PAPER_SLIPPAGE, DEFAULT_STRATEGY_CAP, MODEL_BASELINE, MODEL_F11_F08, MODEL_F11_ONLY, DemoGuardrails, FundingSchedule, default_demo_rules, execution_profile, replay_official_demo_lifecycle, run_offline_lifecycle
from factorlab.experiments.grid_synthetic import generate_stochastic_grid_paths
from factorlab.experiments.grid_monte_carlo import close_bars, stress_paths
from factorlab.research.monte_carlo.reliability import summarize_paths

D = Decimal

PRIMARY_PROFILES = ("IDEAL_LIMIT_FILL", "DELAYED_EXIT_FILL")
ALL_PROFILES = (
    "IDEAL_LIMIT_FILL",
    "LIMITED_CAPACITY_PARTIAL",
    "DELAYED_EXIT_FILL",
    "UNFILLED_EXIT_TIMEOUT",
    "GAP_AND_CANCEL_FAULT",
)
OBSERVED_DEMO_FUNDING_BPS = 22.9669
NORMAL_PERP_FUNDING_BPS = 0.125
FUNDING_SPIKE_BPS = 50.0


def _parse_utc(value: str) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        return ts.tz_localize("UTC")
    return ts.tz_convert("UTC")


def _eval_path_worker(payload: tuple[Any, ...]) -> dict[str, Any]:
    """Process-pool worker executing one offline lifecycle path."""
    (
        prices,
        start_iso,
        guardrails,
        assumptions,
        funding,
        strategy_cap_usdt,
        tag,
    ) = payload
    bars = close_bars(prices, start_iso)
    res = run_offline_lifecycle(
        bars,
        rules=default_demo_rules(),
        guardrails=guardrails,
        assumptions=assumptions,
        funding=funding,
        opening_wallet=DEFAULT_DEMO_WALLET,
        strategy_cap_usdt=strategy_cap_usdt,
        interval="1h",
        instrument_id="NVDAUSDT",
        account_id=f"r09-{tag}",
        family_prefix="fl-r09",
        store_path=":memory:",
    )
    # Strip verbose per-path logs before IPC return
    return {
        "net_pnl_usdt": res["net_pnl_usdt"],
        "net_return_pct": res["net_return_pct"],
        "loss_fraction": res["loss_fraction"],
        "max_drawdown": res["max_drawdown"],
        "max_drawdown_pct": res["max_drawdown_pct"],
        "realized_trade_gross_usdt": res["realized_trade_gross_usdt"],
        "fees_usdt": res["fees_usdt"],
        "slippage_usdt": res["slippage_usdt"],
        "realized_funding_usdt": res["realized_funding_usdt"],
        "funding_erosion_of_cap_pct": res["funding_erosion_of_cap_pct"],
        "funding_erosion_of_gross_pct": res["funding_erosion_of_gross_pct"],
        "grid_cycles": res["grid_cycles"],
        "fills_total": res["fills_total"],
        "posts_consumed": res["posts_consumed"],
        "holding_hours": res["holding_hours"],
        "paused_with_inventory_hours": res["paused_with_inventory_hours"],
        "residual_inventory": res["residual_inventory"],
        "residual_notional_usdt": res["residual_notional_usdt"],
        "stranded_at_end": res["stranded_at_end"],
        "breakout_events": res["breakout_events"],
        "flat_after_breakout_events": res["flat_after_breakout_events"],
        "exit_orders_submitted": res["exit_orders_submitted"],
        "exit_orders_filled": res["exit_orders_filled"],
        "exit_orders_partial_events": res["exit_orders_partial_events"],
        "exit_reprices": res["exit_reprices"],
        "exit_cancel_faults": res["exit_cancel_faults"],
        "exit_reconcile_recoveries": res["exit_reconcile_recoveries"],
        "dust_protections_triggered": res["dust_protections_triggered"],
        "exit_block_counts": res["exit_block_counts"],
        "mean_exit_delay_hours": res["mean_exit_delay_hours"],
        "max_exit_delay_hours": res["max_exit_delay_hours"],
        "rotations_completed": res["rotations_completed"],
        "rotations_blocked_count": res["rotations_blocked_count"],
        "generations_total": res["generations_total"],
        "halted": res["halted"],
        "halt_reason": res["halt_reason"],
        "final_state": res["final_state"],
        "reconciled_zero_residual": res["reconciled_zero_residual"],
    }


def _eval_hist_window_worker(payload: tuple[Any, ...]) -> dict[str, Any]:
    (
        win_id,
        sample_type,
        start_utc,
        end_utc,
        w_bars,
        guardrails,
        assumptions,
        funding,
        strategy_cap_usdt,
        tag,
    ) = payload
    res = run_offline_lifecycle(
        w_bars,
        rules=default_demo_rules(),
        guardrails=guardrails,
        assumptions=assumptions,
        funding=funding,
        opening_wallet=DEFAULT_DEMO_WALLET,
        strategy_cap_usdt=strategy_cap_usdt,
        interval="1h",
        instrument_id="NVDAUSDT",
        account_id=f"r09-hist-{tag}",
        family_prefix="fl-hist",
        store_path=":memory:",
    )
    anchor = float(w_bars[0]["close"])
    end_px = float(w_bars[-1]["close"])
    return {
        "window_id": win_id,
        "sample_type": sample_type,
        "start_utc": start_utc,
        "end_utc": end_utc,
        "hours": len(w_bars),
        "anchor_price": round(anchor, 4),
        "end_price": round(end_px, 4),
        "nvda_return_pct": round((end_px - anchor) / anchor * 100.0, 4),
        "would_breach_demo_7usdt_cap": bool(0.04 * anchor * 0.99 > 7.0),
        "model_label": res["model_label"],
        "execution_profile": res["execution_profile"],
        "evidence_label": res["evidence_label"],
        "funding_label": res["funding_label"],
        "strategy_cap_usdt": float(strategy_cap_usdt),
        "net_pnl_usdt": round(res["net_pnl_usdt"], 6),
        "net_return_pct": round(res["net_return_pct"], 4),
        "max_drawdown_pct": round(res["max_drawdown_pct"], 4),
        "realized_trade_gross_usdt": round(res["realized_trade_gross_usdt"], 6),
        "fees_usdt": round(res["fees_usdt"], 6),
        "slippage_usdt": round(res["slippage_usdt"], 6),
        "realized_funding_usdt": round(res["realized_funding_usdt"], 6),
        "funding_erosion_of_cap_pct": round(res["funding_erosion_of_cap_pct"], 4),
        "holding_hours": round(res["holding_hours"], 2),
        "mean_exit_delay_hours": round(res["mean_exit_delay_hours"], 2),
        "max_exit_delay_hours": round(res["max_exit_delay_hours"], 2),
        "residual_inventory": round(res["residual_inventory"], 4),
        "stranded_at_end": res["stranded_at_end"],
        "breakout_events": res["breakout_events"],
        "flat_after_breakout_events": res["flat_after_breakout_events"],
        "rotations_completed": res["rotations_completed"],
        "rotations_blocked_count": res["rotations_blocked_count"],
        "generations_total": res["generations_total"],
        "exit_orders_submitted": res["exit_orders_submitted"],
        "exit_orders_filled": res["exit_orders_filled"],
        "exit_reprices": res["exit_reprices"],
        "exit_cancel_faults": res["exit_cancel_faults"],
        "dust_protections_triggered": res["dust_protections_triggered"],
        "halted": res["halted"],
        "halt_reason": res["halt_reason"],
        "final_state": res["final_state"],
        "reconciled_zero_residual": res["reconciled_zero_residual"],
    }


def _aggregate_path_metrics(
    path_metrics: list[dict[str, Any]],
    *,
    scenario: str,
    description: str,
    model_label: str,
    execution_profile_name: str,
    funding_label: str,
    strategy_cap_usdt: Decimal,
    horizon_hours: int,
    seed: int,
    paired_baseline: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    losses = np.asarray([m["loss_fraction"] for m in path_metrics], dtype=float)
    returns_pct = np.asarray([m["net_return_pct"] for m in path_metrics], dtype=float)
    dds = np.asarray([m["max_drawdown"] for m in path_metrics], dtype=float)
    holds = np.asarray([m["holding_hours"] for m in path_metrics], dtype=float)
    delays = np.asarray([m["mean_exit_delay_hours"] for m in path_metrics], dtype=float)
    res_inv = np.asarray([m["residual_inventory"] for m in path_metrics], dtype=float)
    fund_usd = np.asarray([m["realized_funding_usdt"] for m in path_metrics], dtype=float)
    gross_usd = np.asarray([m["realized_trade_gross_usdt"] for m in path_metrics], dtype=float)
    fund_cap_pct = np.asarray([m["funding_erosion_of_cap_pct"] for m in path_metrics], dtype=float)

    rel = summarize_paths(
        losses,
        dds,
        threshold=0.05,
        confidences=(0.95, 0.99),
        resamples=499,
        bootstrap_seed=seed,
    )
    total_breakouts = sum(m["breakout_events"] for m in path_metrics)
    total_flat_bo = sum(m["flat_after_breakout_events"] for m in path_metrics)
    total_rotations = sum(m["rotations_completed"] for m in path_metrics)
    pos_gross_sum = float(np.sum(np.maximum(gross_usd, 0.0)))
    abs_fund_sum = float(np.sum(np.abs(fund_usd)))
    fund_erosion_pos_gross_pct = (
        round(abs_fund_sum / pos_gross_sum * 100.0, 2) if pos_gross_sum > 1e-12 else None
    )

    block_totals: dict[str, int] = {}
    for m in path_metrics:
        for k, v in m["exit_block_counts"].items():
            block_totals[k] = block_totals.get(k, 0) + v

    row: dict[str, Any] = {
        "scenario": scenario,
        "description": description,
        "evidence_label": "CONDITIONAL_RISK_ESTIMATED",
        "model_label": model_label,
        "execution_profile": execution_profile_name,
        "funding_label": funding_label,
        "n_paths": len(path_metrics),
        "horizon_hours": horizon_hours,
        "capital_basis_usdt": str(strategy_cap_usdt),
        "all_paths_zero_fifo_residual": all(m["reconciled_zero_residual"] for m in path_metrics),
        "mean_net_return_pct": round(float(np.mean(returns_pct)), 4),
        "median_net_return_pct": round(float(np.median(returns_pct)), 4),
        "p05_net_return_pct": round(float(np.quantile(returns_pct, 0.05)), 4),
        "p95_net_return_pct": round(float(np.quantile(returns_pct, 0.95)), 4),
        "loss_prob": round(rel["loss_probability"]["estimate"], 4),
        "loss_prob_wilson_95_low": round(rel["loss_probability"]["lower"], 4),
        "loss_prob_wilson_95_high": round(rel["loss_probability"]["upper"], 4),
        "var_95_pct": round(rel["tails"]["0.95"]["var"] * 100.0, 4),
        "cvar_95_pct": round(rel["tails"]["0.95"]["cvar"] * 100.0, 4),
        "cvar_95_boot_low_pct": round(rel["tails"]["0.95"]["cvar_interval"]["lower"] * 100.0, 4),
        "cvar_95_boot_high_pct": round(rel["tails"]["0.95"]["cvar_interval"]["upper"] * 100.0, 4),
        "var_99_pct": round(rel["tails"]["0.99"]["var"] * 100.0, 4),
        "cvar_99_pct": round(rel["tails"]["0.99"]["cvar"] * 100.0, 4),
        "tail_95_status": rel["tails"]["0.95"]["statistical_status"],
        "max_dd_median_pct": round(rel["maximum_drawdown_quantiles"]["0.5"]["estimate"] * 100.0, 4),
        "max_dd_p95_pct": round(rel["maximum_drawdown_quantiles"]["0.95"]["estimate"] * 100.0, 4),
        "max_dd_max_pct": round(float(np.max(dds) * 100.0), 4),
        "mean_holding_hours": round(float(np.mean(holds)), 2),
        "p95_holding_hours": round(float(np.quantile(holds, 0.95)), 2),
        "mean_exit_delay_hours": round(float(np.mean(delays)), 2),
        "p95_exit_delay_hours": round(float(np.quantile(delays, 0.95)), 2),
        "mean_residual_inventory": round(float(np.mean(res_inv)), 4),
        "p95_residual_inventory": round(float(np.quantile(res_inv, 0.95)), 4),
        "stranded_tail_rate": round(float(np.mean([m["stranded_at_end"] for m in path_metrics])), 4),
        "mean_funding_usdt": round(float(np.mean(fund_usd)), 6),
        "mean_funding_erosion_cap_pct": round(float(np.mean(fund_cap_pct)), 4),
        "funding_erosion_pos_gross_pct": fund_erosion_pos_gross_pct,
        "mean_grid_cycles": round(float(np.mean([m["grid_cycles"] for m in path_metrics])), 4),
        "mean_breakouts": round(float(total_breakouts / len(path_metrics)), 3),
        "mean_rotations": round(float(total_rotations / len(path_metrics)), 3),
        "rotation_success_rate_per_breakout": (
            round(total_rotations / total_breakouts, 4) if total_breakouts > 0 else None
        ),
        "rotation_success_rate_per_flat": (
            round(total_rotations / total_flat_bo, 4) if total_flat_bo > 0 else None
        ),
        "mean_generations": round(float(np.mean([m["generations_total"] for m in path_metrics])), 3),
        "mean_exit_reprices": round(float(np.mean([m["exit_reprices"] for m in path_metrics])), 3),
        "halt_rate": round(float(np.mean([m["halted"] for m in path_metrics])), 4),
        "top_exit_block_reason": max(block_totals, key=block_totals.get) if block_totals else None,
        "exit_block_totals": block_totals,
    }

    if paired_baseline is not None:
        base_ret = np.asarray([m["net_return_pct"] for m in paired_baseline], dtype=float)
        base_loss = np.asarray([m["loss_fraction"] for m in paired_baseline], dtype=float)
        base_dd = np.asarray([m["max_drawdown"] for m in paired_baseline], dtype=float)
        base_rel = summarize_paths(
            base_loss,
            base_dd,
            threshold=0.05,
            confidences=(0.95,),
            resamples=299,
            bootstrap_seed=seed,
        )
        ret_diff = returns_pct - base_ret
        dd_diff = (dds - base_dd) * 100.0
        row.update(
            {
                "delta_mean_return_vs_baseline_pp": round(float(np.mean(ret_diff)), 4),
                "delta_var_95_vs_baseline_pp": round(
                    (rel["tails"]["0.95"]["var"] - base_rel["tails"]["0.95"]["var"]) * 100.0, 4
                ),
                "delta_cvar_95_vs_baseline_pp": round(
                    (rel["tails"]["0.95"]["cvar"] - base_rel["tails"]["0.95"]["cvar"]) * 100.0, 4
                ),
                "delta_max_dd_p95_vs_baseline_pp": round(
                    (
                        rel["maximum_drawdown_quantiles"]["0.95"]["estimate"]
                        - base_rel["maximum_drawdown_quantiles"]["0.95"]["estimate"]
                    )
                    * 100.0,
                    4,
                ),
                "paired_return_improved_rate": round(float(np.mean(ret_diff > 1e-6)), 4),
                "paired_return_worsened_rate": round(float(np.mean(ret_diff < -1e-6)), 4),
                "paired_dd_improved_rate": round(float(np.mean(dd_diff < -1e-6)), 4),
                "paired_dd_worsened_rate": round(float(np.mean(dd_diff > 1e-6)), 4),
            }
        )
    return row








