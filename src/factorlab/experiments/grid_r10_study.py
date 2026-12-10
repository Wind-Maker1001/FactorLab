"""P8-R10 Full Study Orchestrator: Paired Backtests, Walk-Forward, Sensitivity,
Deterministic Stress, Stochastic Monte Carlo Tail Risk, and Report Rendering.

All backtests reuse FactorLab's authoritative Paper execution engine via
``grid_funding_adaptive.run_paired_window``.
"""

from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import math
import os
from pathlib import Path
import tempfile
from time import perf_counter
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats as scipy_stats

from factorlab._identity import source_context_root
from factorlab.compute import chunksize_for_tasks, create_process_pool
from factorlab.experiments.grid_funding_adaptive import DEMO_OBSERVED_HOURLY_FUNDING_BPS, EXECUTION_MODEL_VERSION, NORMAL_PERP_HOURLY_FUNDING_BPS, FundingPolicy, VolatilityPolicy, parse_utc, run_paired_window, run_paired_window_multi_overlay, validate_hourly_timeline
from factorlab.experiments.grid_synthetic import generate_stochastic_grid_paths
from factorlab.experiments.grid_monte_carlo import SCENARIO as MC_SCENARIO, close_bars, stress_paths
from factorlab.experiments.provenance import capture_provenance
from factorlab.research.monte_carlo import _loss_tail
from factorlab.research.monte_carlo.reliability import summarize_paths

HISTORICAL_REPLAY_CAPITAL = Decimal("10.00")
DEMO_ANCHOR_CAPITAL = Decimal("7.00")
DEMO_ANCHOR_PRICE = 132.89
SYNTHETIC_CAPACITY_NORMAL = Decimal("0.10")
SYNTHETIC_CAPACITY_THIN = Decimal("0.02")




def build_nonoverlapping_weekly_windows(
    bars: list[dict[str, Any]],
    *,
    first_start: datetime = datetime(2026, 5, 15, 0, 0, tzinfo=timezone.utc),
    window_hours: int = 168,
    warmup_hours: int = 96,
) -> list[dict[str, Any]]:
    """Slice continuous 1h bars into non-overlapping 7-day windows with strictly prior warmup closes."""
    if window_hours < 1 or warmup_hours < 0:
        raise ValueError("Positive window hours and nonnegative warmup required")
    bar_times = list(validate_hourly_timeline([b["time"] for b in bars]).to_pydatetime())
    time_to_idx = {t: i for i, t in enumerate(bar_times)}
    last_time = bar_times[-1] + timedelta(hours=1)
    windows: list[dict[str, Any]] = []
    idx = 0
    cursor = first_start
    while cursor + timedelta(hours=window_hours) <= last_time:
        end_excl = cursor + timedelta(hours=window_hours)
        if cursor not in time_to_idx:
            raise ValueError("Weekly window start missing from hourly timeline")
        start_i = time_to_idx[cursor]
        end_i = start_i + window_hours
        if end_i > len(bars):
            break
        w_bars = bars[start_i:end_i]
        validate_hourly_timeline([b["time"] for b in w_bars], start=cursor, end=end_excl)
        if windows and windows[-1]["end_exclusive_utc"] != cursor.isoformat():
            raise ValueError("Weekly test windows must be adjacent and non-overlapping")
        warm_start = max(0, start_i - warmup_hours)
        warmup_closes = [float(b["close"]) for b in bars[warm_start:start_i]]
        idx += 1
        r08_tag = f"I{idx}" if idx <= 3 else (f"C{idx - 3}" if idx <= 11 else f"O{idx - 11}")
        windows.append(
            {
                "window_idx": idx,
                "window_id": f"W{idx:02d}",
                "r08_label": r08_tag,
                "start_utc": cursor.isoformat(),
                "end_exclusive_utc": end_excl.isoformat(),
                "bars": w_bars,
                "warmup_closes": warmup_closes,
                "start_bar_index": start_i,
            }
        )
        cursor = end_excl
    return windows


def validate_research_windows(all_bars: list[dict[str, Any]], windows: list[dict[str, Any]]) -> None:
    """Check caller-supplied windows too, before fitting any walk-forward arm."""
    times = validate_hourly_timeline([b["time"] for b in all_bars])
    previous_end = None
    for w in windows:
        start, end = parse_utc(w["start_utc"]), parse_utc(w["end_exclusive_utc"])
        actual = validate_hourly_timeline([b["time"] for b in w["bars"]], start=start, end=end)
        i = w["start_bar_index"]
        if i < 0 or not actual.equals(times[i:i + len(actual)]):
            raise ValueError("Research window differs from source timeline")
        if previous_end is not None and start != previous_end:
            raise ValueError("Research windows must be adjacent and non-overlapping")
        previous_end = end


def _compute_ref_vol_from_bars(bars: list[dict[str, Any]], end_idx_exclusive: int) -> float:
    closes = np.asarray([float(b["close"]) for b in bars[:end_idx_exclusive]], dtype=float)
    rets = np.diff(np.log(closes))
    return float(np.std(rets, ddof=1))


def _window_worker(payload: tuple[Any, ...]) -> dict[str, Any]:
    (
        tmp_root_str,
        tag,
        window_meta,
        strategy_id,
        funding_policy,
        vol_policy,
        funding_events,
        funding_scale,
        constant_hourly_bps,
        regime_switch_bps,
        capital,
        provenance,
    ) = payload
    out_dir = Path(tmp_root_str) / tag
    m = run_paired_window(
        out_dir,
        strategy_id=strategy_id,
        bars=window_meta["bars"],
        capital=capital,
        funding_events=funding_events,
        funding_policy=funding_policy,
        vol_policy=vol_policy,
        warmup_closes=window_meta["warmup_closes"],
        funding_scale=funding_scale,
        constant_hourly_bps=constant_hourly_bps,
        regime_switch_bps=regime_switch_bps,
        provenance=provenance,
        account_id=f"r10-{tag}",
        cleanup_dir=True,
    )
    m["window_idx"] = window_meta["window_idx"]
    m["window_id"] = window_meta["window_id"]
    m["r08_label"] = window_meta["r08_label"]
    m["start_utc"] = window_meta["start_utc"]
    m["end_exclusive_utc"] = window_meta["end_exclusive_utc"]
    m["would_breach_7u_cap"] = bool(0.04 * window_meta["bars"][0]["close"] * 0.99 > 7.0)
    return m


def _slice_window_funding(
    funding_events: list[tuple[datetime, Decimal, Decimal, str]],
    start_utc_iso: str,
    end_excl_utc_iso: str,
    *,
    lookback_hours: int = 96,
) -> list[tuple[datetime, Decimal, Decimal, str]]:
    """Slice only the causal funding events relevant to one window (plus lookback buffer).

    When ``lookback_hours > 0``, also preserves the latest event strictly before
    ``win_start`` so ``causal_funding_rate_bps_h`` computes the exact same inter-event
    gap as when given the full funding history.
    """
    if not funding_events:
        return []
    win_start = parse_utc(start_utc_iso) - timedelta(hours=lookback_hours)
    win_end = parse_utc(end_excl_utc_iso)
    sliced = [ev for ev in funding_events if win_start <= ev[0] < win_end]
    if lookback_hours > 0:
        pre = None
        for ev in funding_events:
            if ev[0] < win_start and (pre is None or ev[0] > pre[0]):
                pre = ev
        if pre is not None:
            sliced.insert(0, pre)
    return sliced


def _execute_tasks_parallel(
    tasks: list[tuple[Any, ...]],
    max_workers: int,
    *,
    executor: ProcessPoolExecutor | None = None,
) -> list[dict[str, Any]]:
    if max_workers <= 1 or len(tasks) <= 2:
        return [_window_worker(t) for t in tasks]
    chunksize = chunksize_for_tasks(len(tasks), max_workers)
    if executor is not None:
        return list(executor.map(_window_worker, tasks, chunksize=chunksize))
    with create_process_pool(max_workers) as pool:
        return list(pool.map(_window_worker, tasks, chunksize=chunksize))


def summarize_window_group(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate paired metrics across a set of windows (with funding included in VaR/CVaR/DD)."""
    if not rows:
        return {}
    df = pd.DataFrame(rows)
    rets_with = df["risk_budget_return_with_funding_pct"].to_numpy(dtype=float) / 100.0
    rets_ex = df["risk_budget_return_ex_funding_pct"].to_numpy(dtype=float) / 100.0
    losses_with = -rets_with
    losses_ex = -rets_ex
    var95_with, cvar95_with = _loss_tail(losses_with, 0.95)
    var95_ex, cvar95_ex = _loss_tail(losses_ex, 0.95)
    return {
        "windows": len(df),
        "total_trade_gross_pnl_usdt": round(float(df["trade_gross_pnl_usdt"].sum()), 6),
        "total_fees_usdt": round(float(df["fees_usdt"].sum()), 6),
        "total_slippage_usdt": round(float(df["slippage_usdt"].sum()), 6),
        "total_trade_net_pnl_usdt": round(float(df["trade_net_pnl_usdt"].sum()), 6),
        "total_funding_pnl_usdt": round(float(df["funding_pnl_usdt"].sum()), 6),
        "total_final_net_pnl_usdt": round(float(df["final_net_pnl_usdt"].sum()), 6),
        "mean_final_net_pnl_usdt": round(float(df["final_net_pnl_usdt"].mean()), 6),
        "mean_risk_budget_return_ex_funding_pct": round(float(df["risk_budget_return_ex_funding_pct"].mean()), 4),
        "mean_risk_budget_return_with_funding_pct": round(float(df["risk_budget_return_with_funding_pct"].mean()), 4),
        "median_risk_budget_return_with_funding_pct": round(float(df["risk_budget_return_with_funding_pct"].median()), 4),
        "positive_windows": int((df["final_net_pnl_usdt"] > 0).sum()),
        "positive_window_rate_pct": round(float((df["final_net_pnl_usdt"] > 0).mean() * 100.0), 2),
        "active_trade_windows": int((df["fills_count"] > 0).sum()),
        "mean_max_drawdown_ex_funding_pct": round(float(df["max_drawdown_ex_funding_pct"].mean()), 4),
        "mean_max_drawdown_with_funding_pct": round(float(df["max_drawdown_with_funding_pct"].mean()), 4),
        "worst_max_drawdown_with_funding_pct": round(float(df["max_drawdown_with_funding_pct"].max()), 4),
        "var95_ex_funding_pct": round(float(var95_ex * 100.0), 4),
        "cvar95_ex_funding_pct": round(float(cvar95_ex * 100.0), 4),
        "var95_with_funding_pct": round(float(var95_with * 100.0), 4),
        "cvar95_with_funding_pct": round(float(cvar95_with * 100.0), 4),
        "mean_order_fill_rate": round(float(df["order_fill_rate"].mean()), 4),
        "mean_fills_per_window": round(float(df["fills_count"].mean()), 3),
        "total_grid_cycles": int(df["grid_cycles"].sum()),
        "mean_holding_hours": round(float(df["mean_holding_hours"].mean()), 2),
        "mean_paused_with_inventory_hours": round(float(df["paused_with_inventory_hours"].mean()), 2),
        "mean_turnover_ratio": round(float(df["turnover_ratio"].mean()), 4),
        "mean_notional_usdt": round(float(df["mean_notional_usdt"].mean()), 4),
        "mean_unrealized_pnl_usdt": round(float(df["unrealized_pnl_usdt"].mean()), 6),
        "mean_excess_vs_equal_bh_usdt": round(float(df["excess_vs_equal_bh_usdt"].mean()), 6),
        "total_excess_vs_equal_bh_usdt": round(float(df["excess_vs_equal_bh_usdt"].sum()), 6),
        "mean_excess_vs_equal_bh_pct": round(float(df["excess_vs_equal_bh_pct"].mean()), 4),
        "risk_adjusted_objective": round(float(np.mean(rets_with) - 0.5 * cvar95_with), 6),
    }


def paired_statistical_test(
    candidate_vals: np.ndarray,
    control_vals: np.ndarray,
    *,
    n_bootstrap: int = 10_000,
    seed: int = 202610,
) -> dict[str, Any]:
    """Paired bootstrap CI, Wilcoxon signed-rank test, and paired t-test on window differences."""
    diff = np.asarray(candidate_vals, dtype=float) - np.asarray(control_vals, dtype=float)
    n = len(diff)
    if n == 0:
        return {"n": 0}
    mean_diff = float(np.mean(diff))
    median_diff = float(np.median(diff))
    std_diff = float(np.std(diff, ddof=1)) if n > 1 else 0.0
    win_rate = float(np.mean(diff > 0))
    tie_rate = float(np.mean(np.isclose(diff, 0.0, atol=1e-12)))
    loss_rate = float(np.mean(diff < 0))

    rng = np.random.default_rng(seed)
    idx = rng.integers(0, n, size=(n_bootstrap, n))
    boot_means = diff[idx].mean(axis=1)
    ci_low, ci_high = float(np.quantile(boot_means, 0.025)), float(np.quantile(boot_means, 0.975))
    # Two-sided bootstrap p-value around zero
    p_boot = float(2.0 * min(np.mean(boot_means <= 0.0), np.mean(boot_means >= 0.0)))
    p_boot = min(1.0, max(1.0 / n_bootstrap, p_boot))

    nonzero = diff[~np.isclose(diff, 0.0, atol=1e-12)]
    if len(nonzero) >= 3:
        w_res = scipy_stats.wilcoxon(nonzero, alternative="two-sided", zero_method="wilcox")
        wilcoxon_p = float(w_res.pvalue)
    else:
        wilcoxon_p = 1.0

    if n >= 2 and std_diff > 1e-12:
        t_res = scipy_stats.ttest_rel(candidate_vals, control_vals)
        t_stat, t_p = float(t_res.statistic), float(t_res.pvalue)
    else:
        t_stat, t_p = 0.0, 1.0

    return {
        "n_windows": n,
        "mean_diff_pct": round(mean_diff, 4),
        "median_diff_pct": round(median_diff, 4),
        "std_diff_pct": round(std_diff, 4),
        "win_rate_pct": round(win_rate * 100.0, 2),
        "tie_rate_pct": round(tie_rate * 100.0, 2),
        "loss_rate_pct": round(loss_rate * 100.0, 2),
        "bootstrap_95ci_low_pct": round(ci_low, 4),
        "bootstrap_95ci_high_pct": round(ci_high, 4),
        "bootstrap_p_value": round(p_boot, 4),
        "wilcoxon_p_value": round(wilcoxon_p, 4),
        "paired_t_stat": round(t_stat, 4),
        "paired_t_p_value": round(t_p, 4),
        "ci_strictly_positive": bool(ci_low > 0.0),
        "statistically_significant_05": bool(ci_low > 0.0 and wilcoxon_p < 0.05),
    }


def _window_multi_overlay_worker(payload: tuple[Any, ...]) -> tuple[str, str, dict[str, dict[str, Any]]]:
    (
        tmp_root_str,
        tag,
        window_meta,
        strategy_id,
        vol_policy,
        funding_events,
        overlays,
        capital,
        provenance,
    ) = payload
    out_dir = Path(tmp_root_str) / tag
    res_map = run_paired_window_multi_overlay(
        out_dir,
        strategy_id=strategy_id,
        bars=window_meta["bars"],
        capital=capital,
        overlays=overlays,
        funding_events=funding_events,
        vol_policy=vol_policy,
        warmup_closes=window_meta["warmup_closes"],
        provenance=provenance,
        account_id=f"r10-{tag}",
        cleanup_dir=True,
    )
    for m in res_map.values():
        m["window_idx"] = window_meta["window_idx"]
        m["window_id"] = window_meta["window_id"]
        m["r08_label"] = window_meta["r08_label"]
        m["start_utc"] = window_meta["start_utc"]
        m["end_exclusive_utc"] = window_meta["end_exclusive_utc"]
        m["would_breach_7u_cap"] = bool(0.04 * window_meta["bars"][0]["close"] * 0.99 > 7.0)
    return strategy_id, window_meta["window_id"], res_map


def precompute_ac_multi_regime(
    all_bars: list[dict[str, Any]],
    windows: list[dict[str, Any]],
    funding_events: list[tuple[datetime, Decimal, Decimal, str]],
    c_policies: list[VolatilityPolicy],
    overlays: list[tuple[str, float, float | None, tuple[int, float, float] | None]],
    *,
    initial_train_windows: int = 9,
    step_windows: int = 3,
    max_workers: int = 4,
    provenance: dict[str, Any] | None = None,
    executor: ProcessPoolExecutor | None = None,
) -> dict[str, Any]:
    """Run funding-independent arms (A and C) ONCE per (config, window) and compute all funding overlays."""
    validate_research_windows(all_bars, windows)
    n_win = len(windows)
    init_cutoff_bar_idx = windows[initial_train_windows]["start_bar_index"]
    init_sigma_ref = _compute_ref_vol_from_bars(all_bars, init_cutoff_bar_idx)

    # Identify unique fold_sigma_ref values for Strategy C candidates that use extreme_vol_mult.
    fold_specs: list[tuple[int, int, int, float]] = []
    fold_id = 0
    train_end = initial_train_windows
    while train_end < n_win:
        test_end = min(n_win, train_end + step_windows)
        fold_id += 1
        fold_sigma_ref = _compute_ref_vol_from_bars(all_bars, windows[train_end]["start_bar_index"])
        fold_specs.append((fold_id, train_end, test_end, fold_sigma_ref))
        train_end = test_end

    win_funding = {
        w["window_id"]: _slice_window_funding(funding_events, w["start_utc"], w["end_exclusive_utc"], lookback_hours=0)
        for w in windows
    }

    with tempfile.TemporaryDirectory(prefix="factorlab-r10-ac-") as tmp:
        tasks: list[tuple[Any, ...]] = []
        # 1. Base matrix: A_FIXED + C1..C6 (with init_sigma_ref) across all 27 windows
        for w in windows:
            wf = win_funding[w["window_id"]]
            tasks.append((
                tmp, f"base_A_{w['window_id']}", w, "A_FIXED", None,
                wf, overlays, HISTORICAL_REPLAY_CAPITAL, provenance,
            ))
            for cp in c_policies:
                cp_frozen = replace(cp, reference_vol_1h=init_sigma_ref)
                tasks.append((
                    tmp, f"base_{cp.candidate_id}_{w['window_id']}", w, cp.candidate_id, cp_frozen,
                    wf, overlays, HISTORICAL_REPLAY_CAPITAL, provenance,
                ))
        # 2. Per-fold causal sigma_ref runs ONLY for C candidates where extreme_vol_mult is not None (fold >= 2; fold 1 == init_sigma_ref)
        fold_task_meta: list[tuple[int, str, str]] = []
        for fid, tr_end, te_end, f_sigma in fold_specs:
            if fid == 1:
                continue
            for cp in c_policies:
                if cp.extreme_vol_mult is None:
                    continue
                cp_fold = replace(cp, reference_vol_1h=f_sigma)
                for w in windows[:te_end]:
                    tasks.append((
                        tmp, f"f{fid}_{cp.candidate_id}_{w['window_id']}", w, cp.candidate_id, cp_fold,
                        win_funding[w["window_id"]], overlays, HISTORICAL_REPLAY_CAPITAL, provenance,
                    ))
                    fold_task_meta.append((fid, cp.candidate_id, w["window_id"]))

        if max_workers <= 1:
            raw_results = [_window_multi_overlay_worker(t) for t in tasks]
        else:
            chunksize = chunksize_for_tasks(len(tasks), max_workers)
            if executor is not None:
                raw_results = list(executor.map(_window_multi_overlay_worker, tasks, chunksize=chunksize))
            else:
                with create_process_pool(max_workers) as pool:
                    raw_results = list(pool.map(_window_multi_overlay_worker, tasks, chunksize=chunksize))

    base_count = len(windows) * (1 + len(c_policies))
    base_by_regime: dict[str, dict[tuple[str, str], dict[str, Any]]] = {ov[0]: {} for ov in overlays}
    for arm_id, win_id, ov_map in raw_results[:base_count]:
        for ov_key, row in ov_map.items():
            base_by_regime[ov_key][(arm_id, win_id)] = row

    fold_by_regime: dict[str, dict[tuple[int, str, str], dict[str, Any]]] = {ov[0]: {} for ov in overlays}
    for (fid, arm_id, win_id), (_, _, ov_map) in zip(fold_task_meta, raw_results[base_count:]):
        for ov_key, row in ov_map.items():
            fold_by_regime[ov_key][(fid, arm_id, win_id)] = row

    return {
        "init_sigma_ref": init_sigma_ref,
        "fold_specs": fold_specs,
        "base_by_regime": base_by_regime,
        "fold_by_regime": fold_by_regime,
    }


def run_expanding_walk_forward(
    all_bars: list[dict[str, Any]],
    windows: list[dict[str, Any]],
    funding_events: list[tuple[datetime, Decimal, Decimal, str]],
    b_policies: list[FundingPolicy],
    c_policies: list[VolatilityPolicy],
    *,
    regime_label: str,
    funding_scale: float = 1.0,
    constant_hourly_bps: float | None = None,
    regime_switch_bps: tuple[int, float, float] | None = None,
    initial_train_windows: int = 9,
    step_windows: int = 3,
    min_mean_fills: float = 0.20,
    max_workers: int = 4,
    provenance: dict[str, Any] | None = None,
    precomputed_ac: dict[str, Any] | None = None,
    executor: ProcessPoolExecutor | None = None,
) -> dict[str, Any]:
    """Run expanding-window Walk-Forward without any validation-window refitting.

    For Strategy C, each fold uses ``sigma_ref`` frozen strictly from bars before
    the fold's test start. Precomputed funding-independent A/C overlays are reused
    without any approximation (exact same Paper ledger).
    """
    validate_research_windows(all_bars, windows)
    if precomputed_ac is None:
        overlays = [(regime_label, funding_scale, constant_hourly_bps, regime_switch_bps)]
        precomputed_ac = precompute_ac_multi_regime(
            all_bars, windows, funding_events, c_policies, overlays,
            initial_train_windows=initial_train_windows, step_windows=step_windows,
            max_workers=max_workers, provenance=provenance, executor=executor,
        )

    init_sigma_ref = precomputed_ac["init_sigma_ref"]
    fold_specs = precomputed_ac["fold_specs"]
    by_arm_win: dict[tuple[str, str], dict[str, Any]] = dict(precomputed_ac["base_by_regime"][regime_label])
    fold_c_cache = precomputed_ac["fold_by_regime"][regime_label]

    max_lb = max((bp.lookback_hours for bp in b_policies), default=24) + 24
    # Run funding-sensitive Strategy B candidates specifically under this funding regime
    with tempfile.TemporaryDirectory(prefix=f"factorlab-r10-wf-b-{regime_label}-") as tmp:
        b_tasks = []
        for w in windows:
            wf = (
                []
                if (constant_hourly_bps is not None or regime_switch_bps is not None)
                else _slice_window_funding(funding_events, w["start_utc"], w["end_exclusive_utc"], lookback_hours=max_lb)
            )
            for bp in b_policies:
                b_tasks.append((
                    tmp, f"{bp.candidate_id}_{w['window_id']}", w, bp.candidate_id, bp, None,
                    wf, funding_scale, constant_hourly_bps, regime_switch_bps,
                    HISTORICAL_REPLAY_CAPITAL, provenance,
                ))
        b_rows = _execute_tasks_parallel(b_tasks, max_workers=max_workers, executor=executor)
    for r in b_rows:
        by_arm_win[(r["strategy_id"], r["window_id"])] = r

    all_arm_ids = ["A_FIXED"] + [p.candidate_id for p in b_policies] + [p.candidate_id for p in c_policies]
    all_rows = [by_arm_win[(arm_id, w["window_id"])] for w in windows for arm_id in all_arm_ids]

    # Expanding Walk-Forward folds
    folds_summary: list[dict[str, Any]] = []
    oos_rows_a: list[dict[str, Any]] = []
    oos_rows_b: list[dict[str, Any]] = []
    oos_rows_c: list[dict[str, Any]] = []

    c_policy_map = {cp.candidate_id: cp for cp in c_policies}
    for fold_id, train_end, test_end, fold_sigma_ref in fold_specs:
        train_wins = windows[:train_end]
        test_wins = windows[train_end:test_end]
        if not train_wins or not test_wins or train_wins[-1]["end_exclusive_utc"] != test_wins[0]["start_utc"]:
            raise ValueError("Walk-forward training/test boundary must be adjacent without overlap")

        # Select best B on train_wins ONLY
        b_scores: list[tuple[float, float, str, dict[str, Any]]] = []
        for bp in b_policies:
            tr = [by_arm_win[(bp.candidate_id, w["window_id"])] for w in train_wins]
            st = summarize_window_group(tr)
            b_scores.append((st["risk_adjusted_objective"], st["mean_fills_per_window"], bp.candidate_id, st))
        b_eligible = [x for x in b_scores if x[1] >= min_mean_fills]
        b_all_flat_fallback = len(b_eligible) == 0
        best_b = max(b_eligible if b_eligible else b_scores, key=lambda x: x[0])
        best_b_id = best_b[2]

        # Select best C on train_wins using fold_sigma_ref (strictly causal)
        def _get_c_row(cp_id: str, win_id: str) -> dict[str, Any]:
            if fold_id == 1 or c_policy_map[cp_id].extreme_vol_mult is None:
                return by_arm_win[(cp_id, win_id)]
            return fold_c_cache[(fold_id, cp_id, win_id)]

        c_scores: list[tuple[float, float, str, dict[str, Any]]] = []
        for cp in c_policies:
            tr = [_get_c_row(cp.candidate_id, w["window_id"]) for w in train_wins]
            st = summarize_window_group(tr)
            c_scores.append((st["risk_adjusted_objective"], st["mean_fills_per_window"], cp.candidate_id, st))
        c_eligible = [x for x in c_scores if x[1] >= min_mean_fills]
        c_all_flat_fallback = len(c_eligible) == 0
        best_c = max(c_eligible if c_eligible else c_scores, key=lambda x: x[0])
        best_c_id = best_c[2]

        a_te_rows = [dict(by_arm_win[("A_FIXED", w["window_id"])], fold_id=fold_id, selected_arm="A_FIXED") for w in test_wins]
        b_te_rows = [dict(by_arm_win[(best_b_id, w["window_id"])], fold_id=fold_id, selected_arm=best_b_id) for w in test_wins]
        c_te_tagged = [dict(_get_c_row(best_c_id, w["window_id"]), fold_id=fold_id, selected_arm=best_c_id) for w in test_wins]

        oos_rows_a.extend(a_te_rows)
        oos_rows_b.extend(b_te_rows)
        oos_rows_c.extend(c_te_tagged)

        st_a_te = summarize_window_group(a_te_rows)
        st_b_te = summarize_window_group(b_te_rows)
        st_c_te = summarize_window_group(c_te_tagged)
        folds_summary.append(
            {
                "regime": regime_label,
                "fold_id": fold_id,
                "train_windows": f"{train_wins[0]['window_id']}..{train_wins[-1]['window_id']}",
                "test_windows": f"{test_wins[0]['window_id']}..{test_wins[-1]['window_id']}",
                "train_count": len(train_wins),
                "test_count": len(test_wins),
                "frozen_sigma_ref_1h_pct": round(fold_sigma_ref * 100.0, 4),
                "selected_b": best_b_id,
                "b_all_flat_fallback": b_all_flat_fallback,
                "selected_b_train_ret_pct": best_b[3]["mean_risk_budget_return_with_funding_pct"],
                "selected_c": best_c_id,
                "c_all_flat_fallback": c_all_flat_fallback,
                "selected_c_train_ret_pct": best_c[3]["mean_risk_budget_return_with_funding_pct"],
                "oos_a_ret_pct": st_a_te["mean_risk_budget_return_with_funding_pct"],
                "oos_b_ret_pct": st_b_te["mean_risk_budget_return_with_funding_pct"],
                "oos_c_ret_pct": st_c_te["mean_risk_budget_return_with_funding_pct"],
                "oos_b_minus_a_pct": round(
                    st_b_te["mean_risk_budget_return_with_funding_pct"]
                    - st_a_te["mean_risk_budget_return_with_funding_pct"],
                    4,
                ),
                "oos_c_minus_a_pct": round(
                    st_c_te["mean_risk_budget_return_with_funding_pct"]
                    - st_a_te["mean_risk_budget_return_with_funding_pct"],
                    4,
                ),
                "oos_a_dd_pct": st_a_te["mean_max_drawdown_with_funding_pct"],
                "oos_b_dd_pct": st_b_te["mean_max_drawdown_with_funding_pct"],
                "oos_c_dd_pct": st_c_te["mean_max_drawdown_with_funding_pct"],
            }
        )

    # 3. Parameter stability & IS vs OOS degradation across all predeclared arms
    is_win_ids = {w["window_id"] for w in windows[:initial_train_windows]}
    oos_win_ids = {w["window_id"] for w in windows[initial_train_windows:]}
    stability_rows: list[dict[str, Any]] = []
    all_arm_ids = ["A_FIXED"] + [p.candidate_id for p in b_policies] + [p.candidate_id for p in c_policies]
    for arm_id in all_arm_ids:
        arm_all = [r for r in all_rows if r["strategy_id"] == arm_id]
        arm_is = [r for r in arm_all if r["window_id"] in is_win_ids]
        arm_oos = [r for r in arm_all if r["window_id"] in oos_win_ids]
        s_all = summarize_window_group(arm_all)
        s_is = summarize_window_group(arm_is)
        s_oos = summarize_window_group(arm_oos)
        stability_rows.append(
            {
                "regime": regime_label,
                "strategy_id": arm_id,
                "family": "A" if arm_id.startswith("A") else ("B" if arm_id.startswith("B") else "C"),
                "full_mean_ret_pct": s_all["mean_risk_budget_return_with_funding_pct"],
                "full_total_net_usdt": s_all["total_final_net_pnl_usdt"],
                "full_total_funding_usdt": s_all["total_funding_pnl_usdt"],
                "full_cvar95_pct": s_all["cvar95_with_funding_pct"],
                "full_max_dd_mean_pct": s_all["mean_max_drawdown_with_funding_pct"],
                "full_fill_rate": s_all["mean_order_fill_rate"],
                "full_mean_fills": s_all["mean_fills_per_window"],
                "full_mean_hold_h": s_all["mean_holding_hours"],
                "full_turnover": s_all["mean_turnover_ratio"],
                "full_excess_bh_pct": s_all["mean_excess_vs_equal_bh_pct"],
                "is_mean_ret_pct": s_is["mean_risk_budget_return_with_funding_pct"],
                "oos_mean_ret_pct": s_oos["mean_risk_budget_return_with_funding_pct"],
                "oos_minus_is_ret_pct": round(
                    s_oos["mean_risk_budget_return_with_funding_pct"]
                    - s_is["mean_risk_budget_return_with_funding_pct"],
                    4,
                ),
                "is_cvar95_pct": s_is["cvar95_with_funding_pct"],
                "oos_cvar95_pct": s_oos["cvar95_with_funding_pct"],
                "is_objective": s_is["risk_adjusted_objective"],
                "oos_objective": s_oos["risk_adjusted_objective"],
            }
        )

    # Spearman rank correlation between IS objective and OOS objective across all B+C candidates
    bc_stab = [r for r in stability_rows if r["family"] in {"B", "C"}]
    is_objs = [r["is_objective"] for r in bc_stab]
    oos_objs = [r["oos_objective"] for r in bc_stab]
    if len(set(is_objs)) > 1 and len(set(oos_objs)) > 1:
        sp = scipy_stats.spearmanr(is_objs, oos_objs)
        rank_corr, rank_p = round(float(sp.statistic), 4), round(float(sp.pvalue), 4)
    else:
        rank_corr, rank_p = 0.0, 1.0

    # Paired statistical tests on OOS Walk-Forward returns & drawdowns
    a_ret_oos = np.asarray([r["risk_budget_return_with_funding_pct"] for r in oos_rows_a], dtype=float)
    b_ret_oos = np.asarray([r["risk_budget_return_with_funding_pct"] for r in oos_rows_b], dtype=float)
    c_ret_oos = np.asarray([r["risk_budget_return_with_funding_pct"] for r in oos_rows_c], dtype=float)

    a_dd_oos = np.asarray([r["max_drawdown_with_funding_pct"] for r in oos_rows_a], dtype=float)
    b_dd_oos = np.asarray([r["max_drawdown_with_funding_pct"] for r in oos_rows_b], dtype=float)
    c_dd_oos = np.asarray([r["max_drawdown_with_funding_pct"] for r in oos_rows_c], dtype=float)

    stat_tests = {
        "regime": regime_label,
        "oos_B_wf_vs_A_return": paired_statistical_test(b_ret_oos, a_ret_oos, seed=202611),
        "oos_C_wf_vs_A_return": paired_statistical_test(c_ret_oos, a_ret_oos, seed=202612),
        # Negative drawdown diff means candidate has LOWER drawdown (improvement)
        "oos_B_wf_vs_A_drawdown_reduction": paired_statistical_test(-b_dd_oos, -a_dd_oos, seed=202613),
        "oos_C_wf_vs_A_drawdown_reduction": paired_statistical_test(-c_dd_oos, -a_dd_oos, seed=202614),
        "is_oos_spearman_rank_corr": rank_corr,
        "is_oos_spearman_p_value": rank_p,
        "selected_b_sequence": [f["selected_b"] for f in folds_summary],
        "selected_c_sequence": [f["selected_c"] for f in folds_summary],
    }

    return {
        "regime": regime_label,
        "initial_sigma_ref_1h": init_sigma_ref,
        "all_rows": all_rows,
        "folds": folds_summary,
        "oos_rows": {"A": oos_rows_a, "B": oos_rows_b, "C": oos_rows_c},
        "oos_summary": {
            "A": summarize_window_group(oos_rows_a),
            "B_wf": summarize_window_group(oos_rows_b),
            "C_wf": summarize_window_group(oos_rows_c),
        },
        "full_summary": {
            arm_id: summarize_window_group([r for r in all_rows if r["strategy_id"] == arm_id])
            for arm_id in all_arm_ids
        },
        "stability": stability_rows,
        "stat_tests": stat_tests,
    }


def run_funding_sensitivity_sweep(
    windows: list[dict[str, Any]],
    funding_events: list[tuple[datetime, Decimal, Decimal, str]],
    b_entry_only: FundingPolicy,
    b_entry_exit: FundingPolicy,
    c_policy: VolatilityPolicy,
    *,
    max_workers: int = 4,
    provenance: dict[str, Any] | None = None,
    executor: ProcessPoolExecutor | None = None,
) -> list[dict[str, Any]]:
    """Sweep funding regimes from 0x to 25x Mainnet + Demo stress + Dynamic Regime Switch."""
    regimes = [
        ("0x_ex_funding", 0.0, None, None),
        ("1x_mainnet_actual", 1.0, None, None),
        ("2x_mainnet", 2.0, None, None),
        ("5x_mainnet", 5.0, None, None),
        ("10x_mainnet", 10.0, None, None),
        ("25x_mainnet", 25.0, None, None),
        ("demo_22.97bps_h", 1.0, DEMO_OBSERVED_HOURLY_FUNDING_BPS, None),
        ("switch_0.125_to_22.97_at_48h", 1.0, None, (48, NORMAL_PERP_HOURLY_FUNDING_BPS, DEMO_OBSERVED_HOURLY_FUNDING_BPS)),
    ]
    b_arms = [
        (f"B_ENTRY_{b_entry_only.candidate_id}", b_entry_only),
        (f"B_EXIT_{b_entry_exit.candidate_id}", b_entry_exit),
    ]
    c_arm_name = f"C_ADAPT_{c_policy.candidate_id}"
    max_lb = max(b_entry_only.lookback_hours, b_entry_exit.lookback_hours) + 24
    win_funding_ac = {
        w["window_id"]: _slice_window_funding(funding_events, w["start_utc"], w["end_exclusive_utc"], lookback_hours=0)
        for w in windows
    }
    win_funding_b = {
        w["window_id"]: _slice_window_funding(funding_events, w["start_utc"], w["end_exclusive_utc"], lookback_hours=max_lb)
        for w in windows
    }

    rows_out: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="factorlab-r10-fsweep-") as tmp:
        # Run funding-independent A and C ONCE per window and overlay all 8 regimes
        ac_tasks = []
        for w in windows:
            wf = win_funding_ac[w["window_id"]]
            ac_tasks.append((tmp, f"A_{w['window_id']}", w, "A_FIXED", None, wf, regimes, HISTORICAL_REPLAY_CAPITAL, provenance))
            ac_tasks.append((tmp, f"C_{w['window_id']}", w, c_arm_name, c_policy, wf, regimes, HISTORICAL_REPLAY_CAPITAL, provenance))
        if max_workers <= 1:
            ac_res = [_window_multi_overlay_worker(t) for t in ac_tasks]
        else:
            chunksize = chunksize_for_tasks(len(ac_tasks), max_workers)
            if executor is not None:
                ac_res = list(executor.map(_window_multi_overlay_worker, ac_tasks, chunksize=chunksize))
            else:
                with create_process_pool(max_workers) as pool:
                    ac_res = list(pool.map(_window_multi_overlay_worker, ac_tasks, chunksize=chunksize))
        ac_by_reg: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for arm_id, _, ov_map in ac_res:
            for reg_name, row in ov_map.items():
                ac_by_reg.setdefault((reg_name, arm_id), []).append(row)

        # Run funding-sensitive B arms per regime
        b_tasks = []
        for reg_name, f_scale, const_bps, sw_bps in regimes:
            for arm_name, bp in b_arms:
                for w in windows:
                    wf = [] if (const_bps is not None or sw_bps is not None) else win_funding_b[w["window_id"]]
                    b_tasks.append((
                        tmp, f"{reg_name}_{arm_name}_{w['window_id']}", w, arm_name, bp, None,
                        wf, f_scale, const_bps, sw_bps, HISTORICAL_REPLAY_CAPITAL, provenance,
                    ))
        b_res = _execute_tasks_parallel(b_tasks, max_workers=max_workers, executor=executor)
        b_idx = 0
        b_by_reg: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for reg_name, _, _, _ in regimes:
            for arm_name, _ in b_arms:
                b_by_reg[(reg_name, arm_name)] = b_res[b_idx : b_idx + len(windows)]
                b_idx += len(windows)

        arm_order = ["A_FIXED", b_arms[0][0], b_arms[1][0], c_arm_name]
        for reg_name, _, _, _ in regimes:
            for arm_name in arm_order:
                chunk = ac_by_reg[(reg_name, arm_name)] if (reg_name, arm_name) in ac_by_reg else b_by_reg[(reg_name, arm_name)]
                s = summarize_window_group(chunk)
                rows_out.append({"funding_regime": reg_name, "strategy_id": arm_name, **s})
    return rows_out


def run_deterministic_stress_suite(
    b_entry_only: FundingPolicy,
    b_entry_exit: FundingPolicy,
    c_policy: VolatilityPolicy,
    *,
    anchor_price: float = DEMO_ANCHOR_PRICE,
    n_steps: int = 168,
    provenance: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Run all 9 required deterministic stress regimes with funding included in tail loss."""
    base_stress = stress_paths(anchor_price, n_steps)
    x = np.linspace(0.0, 1.0, n_steps + 1)
    # Use downward-first oscillations for S1/S7 so long-only Grid enters buys and experiences
    # actual fill/funding/whipsaw dynamics instead of immediately upper-breakout pausing flat.
    extra = {
        "high_funding_range": anchor_price * (1.0 - 0.0102 * np.sin(8.0 * np.pi * x)),
        "unidirectional_rally": anchor_price * (1.0 + 0.25 * x),
        "high_freq_whipsaw": anchor_price * (1.0 - 0.0108 * np.sin(24.0 * np.pi * x)),
        "funding_spike_mild_dip": anchor_price * np.interp(x, [0.0, 0.25, 0.65, 1.0], [1.0, 0.985, 0.96, 0.975]),
    }

    # (scenario_id, category, prices, const_bps, switch_bps, capacity)
    scenarios = [
        ("S1_high_funding_range", "高资金费+区间震荡", extra["high_funding_range"], DEMO_OBSERVED_HOURLY_FUNDING_BPS, None, SYNTHETIC_CAPACITY_NORMAL),
        ("S2_funding_regime_spike", "突发高资金费切换", extra["funding_spike_mild_dip"], None, (48, NORMAL_PERP_HOURLY_FUNDING_BPS, DEMO_OBSERVED_HOURLY_FUNDING_BPS), SYNTHETIC_CAPACITY_NORMAL),
        ("S3_low_volatility", "低波动横盘", base_stress["low_volatility"], NORMAL_PERP_HOURLY_FUNDING_BPS, None, SYNTHETIC_CAPACITY_NORMAL),
        ("S4_unidirectional_rally", "单边上涨(+25%)", extra["unidirectional_rally"], NORMAL_PERP_HOURLY_FUNDING_BPS, None, SYNTHETIC_CAPACITY_NORMAL),
        ("S5_continuous_decline", "单边下跌(-40%)", base_stress["continuous_decline"], DEMO_OBSERVED_HOURLY_FUNDING_BPS, None, SYNTHETIC_CAPACITY_NORMAL),
        ("S6_range_then_gap", "突发跳空(-30%)", base_stress["range_then_gap"], NORMAL_PERP_HOURLY_FUNDING_BPS, None, SYNTHETIC_CAPACITY_NORMAL),
        ("S7_high_freq_whipsaw", "高频反转震荡", extra["high_freq_whipsaw"], NORMAL_PERP_HOURLY_FUNDING_BPS, None, SYNTHETIC_CAPACITY_NORMAL),
        ("S8_thin_capacity_decline", "成交不足(0.02<min_notional)", base_stress["insufficient_rebound"], DEMO_OBSERVED_HOURLY_FUNDING_BPS, None, SYNTHETIC_CAPACITY_THIN),
        ("S9_prolonged_stranded", "长时间残仓+高资费", base_stress["slow_decline"], DEMO_OBSERVED_HOURLY_FUNDING_BPS, None, SYNTHETIC_CAPACITY_NORMAL),
    ]

    arms = [
        ("A_FIXED", None, None),
        (f"B_ENTRY_{b_entry_only.candidate_id}", b_entry_only, None),
        (f"B_EXIT_{b_entry_exit.candidate_id}", b_entry_exit, None),
        (f"C_ADAPT_{c_policy.candidate_id}", None, c_policy),
    ]
    start_iso = "2026-11-24T00:00:00+00:00"
    # Neutral pre-window warmup at calibrated baseline vol (~0.445%/h)
    rng = np.random.default_rng(1010)
    neutral_warmup = list(anchor_price * np.exp(np.cumsum(rng.normal(0.0, c_policy.reference_vol_1h, size=60))))
    # Re-anchor warmup end to anchor_price so no artificial jump at t=0
    scale_fix = anchor_price / neutral_warmup[-1]
    neutral_warmup = [p * scale_fix for p in neutral_warmup]

    rows: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="factorlab-r10-stress-") as tmp:
        for sc_id, category, prices, const_bps, sw_bps, cap_bar in scenarios:
            bars = close_bars(prices, start_iso)
            for arm_name, bp, cp in arms:
                m = run_paired_window(
                    Path(tmp) / f"{sc_id}_{arm_name}",
                    strategy_id=arm_name,
                    bars=bars,
                    capital=DEMO_ANCHOR_CAPITAL,
                    funding_policy=bp,
                    vol_policy=cp,
                    warmup_closes=neutral_warmup,
                    constant_hourly_bps=const_bps,
                    regime_switch_bps=sw_bps,
                    scenario=MC_SCENARIO,
                    synthetic_capacity=cap_bar,
                    provenance=provenance,
                    account_id=f"r10-{sc_id}-{arm_name}",
                    cleanup_dir=True,
                )
                rows.append({"scenario_id": sc_id, "category": category, "capacity_per_bar": str(cap_bar), **m})
    return rows


def _mc_path_worker(payload: tuple[Any, ...]) -> dict[str, Any]:
    (
        tmp_root_str,
        tag,
        prices,
        start_iso,
        strategy_id,
        funding_policy,
        vol_policy,
        warmup_closes,
        const_bps,
        switch_bps,
        provenance,
    ) = payload
    m = run_paired_window(
        Path(tmp_root_str) / tag,
        strategy_id=strategy_id,
        bars=close_bars(prices, start_iso),
        capital=DEMO_ANCHOR_CAPITAL,
        funding_policy=funding_policy,
        vol_policy=vol_policy,
        warmup_closes=warmup_closes,
        constant_hourly_bps=const_bps,
        regime_switch_bps=switch_bps,
        scenario=MC_SCENARIO,
        synthetic_capacity=SYNTHETIC_CAPACITY_NORMAL,
        provenance=provenance,
        account_id=f"r10-mc-{tag}",
        cleanup_dir=True,
    )
    return m


def _mc_multi_overlay_worker(payload: tuple[Any, ...]) -> tuple[str, dict[str, dict[str, Any]]]:
    (
        tmp_root_str,
        tag,
        prices,
        start_iso,
        strategy_id,
        vol_policy,
        warmup_closes,
        overlays,
        provenance,
    ) = payload
    ov_map = run_paired_window_multi_overlay(
        Path(tmp_root_str) / tag,
        strategy_id=strategy_id,
        bars=close_bars(prices, start_iso),
        capital=DEMO_ANCHOR_CAPITAL,
        overlays=overlays,
        vol_policy=vol_policy,
        warmup_closes=warmup_closes,
        scenario=MC_SCENARIO,
        synthetic_capacity=SYNTHETIC_CAPACITY_NORMAL,
        provenance=provenance,
        account_id=f"r10-mc-{tag}",
        cleanup_dir=True,
    )
    return strategy_id, ov_map


def run_stochastic_mc_tail_risk(
    r04b_snapshot: Path,
    b_entry_exit: FundingPolicy,
    c_policy: VolatilityPolicy,
    *,
    anchor_price: float = DEMO_ANCHOR_PRICE,
    n_paths: int = 64,
    n_steps: int = 168,
    seed: int = 810,
    max_workers: int = 4,
    provenance: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Run paired A / B / C across the 6 R08 stochastic tail-risk generators under Normal & Switch-to-Demo funding."""
    paths, _, start_iso = generate_stochastic_grid_paths(
        r04b_snapshot, anchor_price=anchor_price,
        n_paths_map={key: n_paths for key in ("gbm_low_vol_0.5x", "gbm_base_vol_1.0x", "gbm_high_vol_2.0x",
            "moving_block_bootstrap_24h", "regime_bootstrap_24h", "jump_stress_downside")},
        n_steps=n_steps, seed=seed, regime_jump_batch_size=32,
    )
    scenario_paths = [
        (key, volatility * (1.5 if key == "jump_stress_downside" else 1.0), values)
        for key, (_, volatility, values) in paths.items()
    ]

    funding_overlays = [
        ("normal_0.125bps_h", 1.0, NORMAL_PERP_HOURLY_FUNDING_BPS, None),
        ("switch_demo_22.97bps_h_at_48h", 1.0, None, (48, NORMAL_PERP_HOURLY_FUNDING_BPS, DEMO_OBSERVED_HOURLY_FUNDING_BPS)),
    ]
    b_arm_name = f"B_{b_entry_exit.candidate_id}"
    c_arm_name = f"C_{c_policy.candidate_id}"
    arm_order = ["A_FIXED", b_arm_name, c_arm_name]

    summary_rows: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="factorlab-r10-mc-") as tmp:
        pool = create_process_pool(max_workers) if max_workers > 1 else None
        try:
            for sc_name, sc_vol, paths in scenario_paths:
                rng_w = np.random.default_rng(seed + 99)
                w_closes = list(anchor_price * np.exp(np.cumsum(rng_w.normal(0.0, sc_vol, size=60))))
                w_scale = anchor_price / w_closes[-1]
                w_closes = [p * w_scale for p in w_closes]

                # Run A and C ONCE per path with multi-overlay for both funding regimes
                ac_tasks = []
                for pi in range(n_paths):
                    ac_tasks.append((tmp, f"{sc_name}_A_p{pi:03d}", paths[pi], start_iso, "A_FIXED", None, w_closes, funding_overlays, provenance))
                    ac_tasks.append((tmp, f"{sc_name}_C_p{pi:03d}", paths[pi], start_iso, c_arm_name, c_policy, w_closes, funding_overlays, provenance))
                ac_chunk = chunksize_for_tasks(len(ac_tasks), max_workers)
                ac_res = list(pool.map(_mc_multi_overlay_worker, ac_tasks, chunksize=ac_chunk)) if pool else [_mc_multi_overlay_worker(t) for t in ac_tasks]

                by_reg_arm: dict[tuple[str, str], list[dict[str, Any]]] = {}
                for arm_name, ov_map in ac_res:
                    for f_label, row in ov_map.items():
                        by_reg_arm.setdefault((f_label, arm_name), []).append(row)

                # Run funding-sensitive B under each funding regime
                b_tasks = []
                for f_label, _, const_bps, sw_bps in funding_overlays:
                    for pi in range(n_paths):
                        b_tasks.append((
                            tmp, f"{sc_name}_{f_label}_B_p{pi:03d}", paths[pi], start_iso,
                            b_arm_name, b_entry_exit, None, w_closes, const_bps, sw_bps, provenance,
                        ))
                b_chunk = chunksize_for_tasks(len(b_tasks), max_workers)
                b_res = list(pool.map(_mc_path_worker, b_tasks, chunksize=b_chunk)) if pool else [_mc_path_worker(t) for t in b_tasks]
                for fi, (f_label, _, _, _) in enumerate(funding_overlays):
                    by_reg_arm[(f_label, b_arm_name)] = b_res[fi * n_paths : (fi + 1) * n_paths]

                for f_label, _, _, _ in funding_overlays:
                    for arm_name in arm_order:
                        arm_res = by_reg_arm[(f_label, arm_name)]
                        losses_with = np.asarray(
                            [-r["risk_budget_return_with_funding_pct"] / 100.0 for r in arm_res], dtype=float
                        )
                        dds_with = np.asarray(
                            [r["max_drawdown_with_funding_pct"] / 100.0 for r in arm_res], dtype=float
                        )
                        rel = summarize_paths(
                            losses_with, dds_with, threshold=0.05, confidences=(0.95,), resamples=499, bootstrap_seed=seed + 7
                        )
                        tail95 = rel["tails"]["0.95"]
                        summary_rows.append(
                            {
                                "scenario": sc_name,
                                "funding_regime": f_label,
                                "strategy_id": arm_name,
                                "n_paths": n_paths,
                                "mean_return_with_funding_pct": round(float(-np.mean(losses_with) * 100.0), 4),
                                "mean_funding_usdt": round(float(np.mean([r["funding_pnl_usdt"] for r in arm_res])), 6),
                                "loss_prob_pct": round(float(rel["loss_probability"]["estimate"] * 100.0), 2),
                                "loss_prob_ci_low_pct": round(float(rel["loss_probability"]["lower"] * 100.0), 2),
                                "loss_prob_ci_high_pct": round(float(rel["loss_probability"]["upper"] * 100.0), 2),
                                "var95_with_funding_pct": round(float(tail95["var"] * 100.0), 4),
                                "cvar95_with_funding_pct": round(float(tail95["cvar"] * 100.0), 4),
                                "cvar95_ci_low_pct": round(float(tail95["cvar_interval"]["lower"] * 100.0), 4),
                                "cvar95_ci_high_pct": round(float(tail95["cvar_interval"]["upper"] * 100.0), 4),
                                "p95_max_drawdown_with_funding_pct": round(float(np.quantile(dds_with, 0.95) * 100.0), 4),
                                "mean_holding_hours": round(float(np.mean([r["mean_holding_hours"] for r in arm_res])), 2),
                                "mean_paused_inv_hours": round(float(np.mean([r["paused_with_inventory_hours"] for r in arm_res])), 2),
                                "mean_fills": round(float(np.mean([r["fills_count"] for r in arm_res])), 3),
                            }
                        )
                print(f"  [MC] Finished scenario {sc_name} ({n_paths} paths)", flush=True)
        finally:
            if pool is not None:
                pool.shutdown()
    return summary_rows


def determine_verdict(
    wf_mainnet: dict[str, Any],
    wf_demo: dict[str, Any],
    wf_switch: dict[str, Any],
) -> dict[str, Any]:
    """Evidence-driven scientific verdict with zero preconceived bias."""
    m_b = wf_mainnet["stat_tests"]["oos_B_wf_vs_A_return"]
    m_c = wf_mainnet["stat_tests"]["oos_C_wf_vs_A_return"]
    d_b = wf_demo["stat_tests"]["oos_B_wf_vs_A_return"]
    s_b = wf_switch["stat_tests"]["oos_B_wf_vs_A_return"]
    s_c = wf_switch["stat_tests"]["oos_C_wf_vs_A_return"]

    b_mainnet_sig = m_b["statistically_significant_05"]
    c_mainnet_sig = m_c["statistically_significant_05"]
    b_highfund_sig = d_b["statistically_significant_05"] or s_b["statistically_significant_05"]

    if b_mainnet_sig or c_mainnet_sig:
        overall = "ROBUST_ADVANTAGE"
    elif b_highfund_sig and (m_b["mean_diff_pct"] >= -0.05):
        overall = "INCONCLUSIVE_MAINNET_BUT_REGIME_DEFENSIVE_IN_HIGH_FUNDING"
    elif abs(m_b["mean_diff_pct"]) < 0.15 and abs(m_c["mean_diff_pct"]) < 0.15:
        overall = "NO_ROBUST_ADVANTAGE"
    else:
        overall = "INCONCLUSIVE"

    # Official standard label strictly adhering to prompt requirement:
    # if no robust advantage on Mainnet OOS, label clearly as INCONCLUSIVE or NO_ROBUST_ADVANTAGE.
    if b_mainnet_sig or c_mainnet_sig:
        canonical_status = "ROBUST_OOS_ADVANTAGE"
    elif (not b_mainnet_sig and m_b["mean_diff_pct"] <= 0.0) and (not c_mainnet_sig and m_c["mean_diff_pct"] <= 0.0):
        canonical_status = "NO_ROBUST_ADVANTAGE"
    else:
        canonical_status = "INCONCLUSIVE"

    # Recommend next Demo comparison candidate conservatively based on actual numbers
    b_oos_ret_demo = wf_demo["oos_summary"]["B_wf"]["mean_risk_budget_return_with_funding_pct"]
    a_oos_ret_demo = wf_demo["oos_summary"]["A"]["mean_risk_budget_return_with_funding_pct"]
    b_oos_ret_sw = wf_switch["oos_summary"]["B_wf"]["mean_risk_budget_return_with_funding_pct"]
    a_oos_ret_sw = wf_switch["oos_summary"]["A"]["mean_risk_budget_return_with_funding_pct"]

    demo_candidate = (
        "`B_FUNDING_SENSITIVE_GRID`（仅作为高资金费防御性止损/规避护栏对照，而非已验证的正 Alpha 策略）"
        if (b_oos_ret_demo > a_oos_ret_demo + 1.0 and b_oos_ret_sw > a_oos_ret_sw + 0.5)
        else "无（仅保留控制组 A 观察，不晋级任何候选策略）"
    )

    return {
        "canonical_status": canonical_status,
        "detailed_status": overall,
        "b_improves_mainnet_oos_sig": b_mainnet_sig,
        "c_improves_mainnet_oos_sig": c_mainnet_sig,
        "b_improves_high_funding_oos_sig": b_highfund_sig,
        "recommended_next_demo_candidate": demo_candidate,
    }




