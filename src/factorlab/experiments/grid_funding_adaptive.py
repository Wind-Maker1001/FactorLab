"""P8-R10: Funding-Sensitive Grid and Volatility-Adaptive Grid research engine.

Reuses FactorLab's authoritative Paper execution authority (``GridExecution``,
``run_experiment``, ``PaperBroker``, ``TradingController``, ``grid_fifo``,
``grid_lifecycle``, and ``grid_funding``).

Strict causality guarantees:
- ``FundingSensitiveGrid`` only reads settled funding events with
  ``funding_time <= current_bar_close_utc``. Future settlements are never visible.
- ``VolatilityAdaptiveGrid`` only uses completed historical closes with
  ``close_time <= current_bar_close_utc`` and a reference volatility frozen on
  the training window.
- Neither strategy intercepts fills already triggered during the current bar
  using end-of-bar signals; cancellations and re-arming apply cleanly for
  subsequent bars.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import math
import statistics
from pathlib import Path
from typing import Any

from factorlab.experiments.grid_fifo import (
    D,
    attribute_events as paper_fifo_attribute_events,
    attribution as paper_fifo_attribution,
)
from factorlab.experiments.grid_funding import (
    cashflow as funding_cashflow,
    position_settlements,
)
from factorlab.strategies.grid_adaptive import (
    parse_utc, FundingPolicy, causal_funding_rate_bps_h, FundingSensitiveGrid,
    validate_hourly_timeline, synthetic_hourly_funding_events, make_grid_config,
    VolatilityPolicy, causal_realized_vol_1h, adaptive_half_width, VolatilityAdaptiveGrid,
)
from factorlab.strategies.grid import GridConfig
from factorlab.strategies.grid_execution import GridExecution, GridRules
from factorlab.trading.contracts import Market, Side, ZERO

EXECUTION_MODEL_VERSION = "NO_F11_NO_F08_STRANDED_POSITION_BASELINE"
PAPER_FEE_RATE = Decimal("0.0003")
PAPER_SLIPPAGE = Decimal("0.0002")
DEMO_OBSERVED_HOURLY_FUNDING_BPS = 22.9669
NORMAL_PERP_HOURLY_FUNDING_BPS = 0.125


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()






def demo_grid_rules() -> GridRules:
    return GridRules(
        quantity_unit=D("0.04"),
        step_size=D("0.01"),
        tick_size=D("0.01"),
        min_quantity=D("0.01"),
        min_notional=D("5"),
    )




# ---------------------------------------------------------------------------
# R10-01: Historical Data Loading, Supplemental Public Fetch & Data Audit
# ---------------------------------------------------------------------------












# ---------------------------------------------------------------------------
# R10-02: Unified Paired Window Backtest & Full Attribution Accounting
# ---------------------------------------------------------------------------


def compute_funding_overlay_series(
    nav_df: pd.DataFrame,
    trades_df: pd.DataFrame,
    *,
    capital: float,
    funding_events: list[tuple[datetime, Decimal, Decimal, str]] | None = None,
    funding_scale: float = 1.0,
    constant_hourly_bps: float | None = None,
    regime_switch_bps: tuple[int, float, float] | None = None,
) -> tuple[float, float, pd.Series]:
    """Compute funding PnL (negative = cost to long), max drawdown with funding, and funded equity series.

    Supports:
    - Exact Binance historical settlement events (with optional ``funding_scale`` multiplier).
    - Constant hourly funding bps stress (e.g. Demo 22.9669 bps/h).
    - Dynamic regime-switch hourly funding ``(switch_hour, pre_bps_h, post_bps_h)``.
    """
    import pandas as pd

    if constant_hourly_bps is not None or regime_switch_bps is not None:
        events = synthetic_hourly_funding_events(
            nav_df["date"], nav_df["close"], constant_hourly_bps=constant_hourly_bps,
            regime_switch_bps=regime_switch_bps,
        )
    else:
        events = [
            (t, px, rate * D(str(funding_scale)), kind) for t, px, rate, kind in (funding_events or [])
        ]
    flows = position_settlements(trades_df.to_dict("records"), events)
    bar_close_times = [parse_utc(d) + timedelta(hours=1, microseconds=-1) for d in nav_df["date"]]
    cum_vals = []
    f_idx = 0
    running = ZERO
    flow_times = [parse_utc(f["time"]) for f in flows]
    for obs in bar_close_times:
        while f_idx < len(flows) and flow_times[f_idx] <= obs:
            running += flows[f_idx]["funding"]
            f_idx += 1
        cum_vals.append(float(running))
    cum_funding = pd.Series(cum_vals, index=nav_df.index)

    funded_equity = nav_df["equity"].astype(float) + cum_funding
    peak = funded_equity.cummax().clip(lower=float(capital))
    dd_series = (1.0 - funded_equity / peak).clip(lower=0.0, upper=1.0)
    return float(cum_funding.iloc[-1]), float(dd_series.max()), funded_equity


def compute_equal_bh_benchmark(
    bars: list[dict[str, Any]],
    *,
    qty: float = 0.04,
    capital: float = 10.0,
    funding_events: list[tuple[datetime, Decimal, Decimal, str]] | None = None,
    funding_scale: float = 1.0,
    constant_hourly_bps: float | None = None,
    regime_switch_bps: tuple[int, float, float] | None = None,
) -> dict[str, float]:
    """Compute equal-quantity (0.04) Buy-and-Hold over the exact same window and funding regime."""
    import numpy as np
    import pandas as pd

    closes = np.asarray([float(b["close"]) for b in bars], dtype=float)
    p0 = closes[0]
    gross_series = qty * (closes - p0)
    if constant_hourly_bps is not None or regime_switch_bps is not None:
        # B&H enters at the first close, just like its historical-event benchmark.
        # The coincident first settlement therefore precedes that entry.
        bh_nav = pd.DataFrame({"date": [b["time"] for b in bars], "close": closes,
                               "equity": capital + gross_series})
        entry = parse_utc(bars[0]["time"]) + timedelta(hours=1, microseconds=-1)
        bh_trades = pd.DataFrame([{"event_time": entry.isoformat(), "side": "BUY", "executed_shares": str(qty)}])
        _, _, funded = compute_funding_overlay_series(
            bh_nav, bh_trades, capital=capital, constant_hourly_bps=constant_hourly_bps,
            regime_switch_bps=regime_switch_bps,
        )
        cum_fund = funded.to_numpy() - bh_nav["equity"].to_numpy()
    else:
        events = funding_events or []
        bar_close_times = [parse_utc(b["time"]) + timedelta(hours=1, microseconds=-1) for b in bars]
        start_close = bar_close_times[0]
        cum_vals = []
        running = ZERO
        e_idx = 0
        # Assume BH enters at first bar close so funding applies to events strictly after start_close.
        for obs in bar_close_times:
            while e_idx < len(events) and events[e_idx][0] <= obs:
                if events[e_idx][0] > start_close:
                    running += funding_cashflow(D(str(qty)), events[e_idx][1], events[e_idx][2] * D(str(funding_scale)))
                e_idx += 1
            cum_vals.append(float(running))
        cum_fund = np.asarray(cum_vals, dtype=float)

    eq_ex = capital + gross_series
    eq_with = capital + gross_series + cum_fund
    dd_ex = float(np.max(np.clip(1.0 - eq_ex / np.maximum.accumulate(np.maximum(eq_ex, capital)), 0.0, 1.0)))
    dd_with = float(np.max(np.clip(1.0 - eq_with / np.maximum.accumulate(np.maximum(eq_with, capital)), 0.0, 1.0)))
    return {
        "bh_gross_pnl_usdt": float(gross_series[-1]),
        "bh_funding_pnl_usdt": float(cum_fund[-1]),
        "bh_net_pnl_with_funding_usdt": float(gross_series[-1] + cum_fund[-1]),
        "bh_return_ex_funding_pct": float(gross_series[-1] / capital * 100.0),
        "bh_return_with_funding_pct": float((gross_series[-1] + cum_fund[-1]) / capital * 100.0),
        "bh_max_drawdown_ex_funding_pct": dd_ex * 100.0,
        "bh_max_drawdown_with_funding_pct": dd_with * 100.0,
    }


def _fifo_holding_hours(
    fifo: dict[str, Any],
    trades_df: pd.DataFrame,
    window_end_utc: datetime,
) -> tuple[float, float]:
    """Quantity-weighted mean holding hours & max holding hours across matched + residual lots."""
    if trades_df.empty:
        return 0.0, 0.0
    by_id = {row.event_id: parse_utc(row.event_time) for row in trades_df.itertuples(index=False)}
    fragments: list[tuple[float, float]] = []
    for m in fifo.get("matches", []):
        h = max(0.0, (by_id[m["sell_event_id"]] - by_id[m["buy_event_id"]]).total_seconds() / 3600.0)
        fragments.append((float(m["quantity"]), h))
    cutoff = window_end_utc - timedelta(microseconds=1)
    for lot in fifo.get("lots", []):
        rem = float(lot["remaining"])
        if rem > 0:
            h = max(0.0, (cutoff - by_id[lot["event_id"]]).total_seconds() / 3600.0)
            fragments.append((rem, h))
    if not fragments:
        return 0.0, 0.0
    tot_q = sum(q for q, _ in fragments)
    mean_h = sum(q * h for q, h in fragments) / tot_q if tot_q > 0 else 0.0
    max_h = max(h for _, h in fragments)
    return mean_h, max_h


def _paired_execution_artifacts(out_dir, *, cleanup_dir, **execution):
    from factorlab.experiments.grid_paper import run_experiment
    from factorlab.experiments.grid_lifecycle import lifecycle_metrics
    import pandas as pd

    if cleanup_dir:
        _, artifacts = run_experiment(out_dir, **execution,
            in_memory_store=True, return_artifacts=True)
        result, nav, trades = artifacts['result'], artifacts['daily'], artifacts['ledger']
        closes = {datetime.fromisoformat(str(row['date']).replace('Z', '+00:00')): D(str(row['close']))
                  for row in artifacts['rows']}
        fifo = paper_fifo_attribute_events(result, artifacts['trades'], closes,
            artifacts['fill_events'], artifacts['state'], funding_events=artifacts['funding_events'] or None)
        life = {'final_state': nav['state'].iloc[-1]}
    else:
        run_experiment(out_dir, **execution)
        fifo = paper_fifo_attribution(out_dir)
        life = lifecycle_metrics(out_dir)
        result = json.loads((out_dir / 'result.json').read_text(encoding='utf-8'))
        nav = pd.read_csv(out_dir / 'daily.csv')
        trades = pd.read_csv(out_dir / 'trades.csv')
    return result, nav, trades, fifo, life


def run_paired_window(
    out_dir: Path,
    *,
    strategy_id: str,
    bars: list[dict[str, Any]],
    capital: Decimal,
    funding_events: list[tuple[datetime, Decimal, Decimal, str]] | None = None,
    funding_policy: FundingPolicy | None = None,
    vol_policy: VolatilityPolicy | None = None,
    warmup_closes: list[float] | None = None,
    funding_scale: float = 1.0,
    constant_hourly_bps: float | None = None,
    regime_switch_bps: tuple[int, float, float] | None = None,
    fee_rate: Decimal = PAPER_FEE_RATE,
    slippage: Decimal = PAPER_SLIPPAGE,
    participation: Decimal = D("0.01"),
    scenario: str | None = None,
    synthetic_capacity: Decimal | None = None,
    provenance: dict[str, Any] | None = None,
    account_id: str = "r10-paired",
    cleanup_dir: bool = False,
) -> dict[str, Any]:
    """Run one strategy arm on one window using the authoritative Paper engine and compute full metrics."""
    import pandas as pd

    anchor = float(bars[0]["close"])
    rules = demo_grid_rules()
    fee_bps = float(fee_rate * 10_000)
    slip_bps = float(slippage * 10_000)

    # Determine initial grid width strictly causally.
    if strategy_id.startswith("C"):
        assert vol_policy is not None
        wc = list(warmup_closes or []) + [anchor]
        init_vol = causal_realized_vol_1h(wc, vol_policy.vol_window_hours, vol_policy.reference_vol_1h)
        init_hw = adaptive_half_width(init_vol, vol_policy)
        cfg = make_grid_config(
            anchor,
            half_width_pct=init_hw,
            max_cash_committed=float(capital),
            fee_bps=fee_bps,
            slippage_bps=slip_bps,
        )

        def grid_factory(*a, **kw):
            return VolatilityAdaptiveGrid(*a, vol_policy=vol_policy, warmup_closes=wc, **kw)

    elif strategy_id.startswith("B"):
        assert funding_policy is not None
        init_hw = 0.01
        cfg = make_grid_config(
            anchor,
            half_width_pct=init_hw,
            max_cash_committed=float(capital),
            fee_bps=fee_bps,
            slippage_bps=slip_bps,
        )
        # Build the exact funding stream visible causally during this window.
        if constant_hourly_bps is not None or regime_switch_bps is not None:
            # Synthesize hourly observed settlements at each bar close matching the stress schedule.
            synth_events: list[tuple[datetime, Decimal, Decimal, str]] = []
            # Include 24h pre-window warmup settlements at initial regime rate so t=0 forecast is realistic.
            start_dt = parse_utc(bars[0]["time"])
            init_bps = constant_hourly_bps if constant_hourly_bps is not None else regime_switch_bps[1]
            for h_back in range(24, 0, -1):
                t_pre = start_dt - timedelta(hours=h_back)
                synth_events.append((t_pre, D(str(anchor)), D(str(init_bps / 10_000.0)), "SyntheticHourly"))
            synth_events.extend(synthetic_hourly_funding_events(
                [b["time"] for b in bars], [b["close"] for b in bars],
                constant_hourly_bps=constant_hourly_bps, regime_switch_bps=regime_switch_bps,
            ))
            visible_funding = synth_events
        else:
            visible_funding = [
                (t, px, rate * D(str(funding_scale)), kind) for t, px, rate, kind in (funding_events or [])
            ]

        def grid_factory(*a, **kw):
            return FundingSensitiveGrid(*a, funding_policy=funding_policy, funding_events=visible_funding, **kw)

    else:
        init_hw = 0.01
        cfg = make_grid_config(
            anchor,
            half_width_pct=init_hw,
            max_cash_committed=float(capital),
            fee_bps=fee_bps,
            slippage_bps=slip_bps,
        )
        grid_factory = None

    result, nav_df, trades_df, fifo_full, life = _paired_execution_artifacts(
        out_dir, cleanup_dir=cleanup_dir, bars=bars, config=cfg, rules=rules,
        capital=capital, fee_rate=fee_rate, slippage=slippage, participation=participation,
        interval="1h", market=Market.BINANCE_USDM, instrument_id="NVDAUSDT",
        scenario=scenario, synthetic_capacity=synthetic_capacity, research_wal=True,
        account_id=account_id, grid_factory=grid_factory, provenance=provenance)
    fifo = fifo_full["summary"]

    if abs(float(fifo["reconciliation_residual"])) > 1e-8:
        raise ValueError(f"FIFO reconciliation residual {fifo['reconciliation_residual']} for {account_id}")

    cap_f = float(capital)
    window_start = parse_utc(bars[0]["time"])
    window_end = parse_utc(bars[-1]["time"]) + timedelta(hours=1)
    w_funding = [e for e in (funding_events or []) if window_start <= e[0] < window_end]

    funding_pnl, dd_with_funding, funded_equity = compute_funding_overlay_series(
        nav_df,
        trades_df,
        capital=cap_f,
        funding_events=w_funding,
        funding_scale=funding_scale,
        constant_hourly_bps=constant_hourly_bps,
        regime_switch_bps=regime_switch_bps,
    )
    bh = compute_equal_bh_benchmark(
        bars,
        qty=0.04,
        capital=cap_f,
        funding_events=w_funding,
        funding_scale=funding_scale,
        constant_hourly_bps=constant_hourly_bps,
        regime_switch_bps=regime_switch_bps,
    )

    fees_usdt = float(fifo["actual_fees"])
    slippage_usdt = float(fifo["actual_slippage"])
    trade_net_pnl = float(fifo["strategy_net_pnl"])
    trade_gross_pnl = trade_net_pnl + fees_usdt + slippage_usdt
    final_net_pnl = trade_net_pnl + funding_pnl
    unrealized_pnl = float(nav_df["unrealized"].iloc[-1])
    final_nav_ex_funding = float(nav_df["equity"].iloc[-1])
    final_nav_with_funding = float(funded_equity.iloc[-1])

    orders = result.get("orders", {})
    submitted_orders = len(orders)
    filled_orders = sum(1 for o in orders.values() if float(o.get("cumulative_filled_quantity", 0)) > 0)
    fill_rate = (filled_orders / submitted_orders) if submitted_orders > 0 else 0.0
    mean_hold_h, max_hold_h = _fifo_holding_hours(fifo_full, trades_df, window_end)

    traded_notional = float(trades_df["trade_notional"].sum()) if not trades_df.empty else 0.0
    turnover_ratio = traded_notional / cap_f
    paused_inv_hours = int((nav_df["inventory"].gt(0) & nav_df["state"].eq("PAUSED")).sum())
    holding_hours = int(nav_df["inventory"].gt(0).sum())

    metrics = {
        "strategy_id": strategy_id,
        "execution_model": EXECUTION_MODEL_VERSION,
        "initial_half_width_pct": round(init_hw * 100.0, 4),
        "capital_usdt": cap_f,
        "anchor_price": round(anchor, 4),
        "end_price": round(float(bars[-1]["close"]), 4),
        "underlying_return_pct": round((float(bars[-1]["close"]) / anchor - 1.0) * 100.0, 4),
        "trade_gross_pnl_usdt": round(trade_gross_pnl, 8),
        "fees_usdt": round(fees_usdt, 8),
        "slippage_usdt": round(slippage_usdt, 8),
        "trade_net_pnl_usdt": round(trade_net_pnl, 8),
        "funding_pnl_usdt": round(funding_pnl, 8),
        "final_net_pnl_usdt": round(final_net_pnl, 8),
        "risk_budget_return_ex_funding_pct": round(trade_net_pnl / cap_f * 100.0, 4),
        "risk_budget_return_with_funding_pct": round(final_net_pnl / cap_f * 100.0, 4),
        "final_nav_ex_funding_usdt": round(final_nav_ex_funding, 8),
        "final_nav_with_funding_usdt": round(final_nav_with_funding, 8),
        "unrealized_pnl_usdt": round(unrealized_pnl, 8),
        "max_drawdown_ex_funding_pct": round(float(nav_df["drawdown"].max()) * 100.0, 4),
        "max_drawdown_with_funding_pct": round(dd_with_funding * 100.0, 4),
        "submitted_orders": submitted_orders,
        "filled_orders": filled_orders,
        "fills_count": int(len(trades_df)),
        "order_fill_rate": round(fill_rate, 4),
        "grid_cycles": int(fifo["grid_cycles"]),
        "mean_holding_hours": round(mean_hold_h, 4),
        "max_holding_hours": round(max_hold_h, 4),
        "holding_hours": holding_hours,
        "holding_time_fraction": round(holding_hours / max(1, len(nav_df)), 4),
        "paused_with_inventory_hours": paused_inv_hours,
        "residual_inventory": float(fifo["residual_inventory"]),
        "traded_notional_usdt": round(traded_notional, 6),
        "turnover_ratio": round(turnover_ratio, 4),
        "mean_notional_usdt": round(float(nav_df["net_exposure"].mean()), 4),
        "max_notional_usdt": round(float(nav_df["net_exposure"].max()), 4),
        "max_committed_usdt": round(float(nav_df["committed"].max()), 4),
        "final_state": life["final_state"],
        "final_state_reason": str(nav_df["state_reason"].iloc[-1]) if pd.notna(nav_df["state_reason"].iloc[-1]) else "",
        "fifo_reconciliation_residual": float(fifo["reconciliation_residual"]),
        "bh_net_pnl_with_funding_usdt": round(bh["bh_net_pnl_with_funding_usdt"], 8),
        "bh_return_with_funding_pct": round(bh["bh_return_with_funding_pct"], 4),
        "excess_vs_equal_bh_usdt": round(final_net_pnl - bh["bh_net_pnl_with_funding_usdt"], 8),
        "excess_vs_equal_bh_pct": round(
            (final_net_pnl - bh["bh_net_pnl_with_funding_usdt"]) / cap_f * 100.0, 4
        ),
        "excess_vs_equal_bh_ex_funding_usdt": round(trade_net_pnl - bh["bh_gross_pnl_usdt"], 8),
    }

    if cleanup_dir and out_dir.exists():
        for p in sorted(out_dir.rglob("*"), reverse=True):
            if p.is_file():
                p.unlink()
            elif p.is_dir():
                p.rmdir()
        out_dir.rmdir()
    return metrics


def run_paired_window_multi_overlay(
    out_dir: Path,
    *,
    strategy_id: str,
    bars: list[dict[str, Any]],
    capital: Decimal,
    overlays: list[tuple[str, float, float | None, tuple[int, float, float] | None]],
    funding_events: list[tuple[datetime, Decimal, Decimal, str]] | None = None,
    vol_policy: VolatilityPolicy | None = None,
    warmup_closes: list[float] | None = None,
    fee_rate: Decimal = PAPER_FEE_RATE,
    slippage: Decimal = PAPER_SLIPPAGE,
    participation: Decimal = D("0.01"),
    scenario: str | None = None,
    synthetic_capacity: Decimal | None = None,
    provenance: dict[str, Any] | None = None,
    account_id: str = "r10-multi",
    cleanup_dir: bool = True,
) -> dict[str, dict[str, Any]]:
    """Run one funding-independent arm (Strategy A or C) once and evaluate multiple funding overlays identically."""
    import pandas as pd

    if strategy_id.startswith("B"):
        raise ValueError("Funding-sensitive Strategy B depends on funding rates and cannot reuse one ledger across regimes")
    anchor = float(bars[0]["close"])
    rules = demo_grid_rules()
    fee_bps = float(fee_rate * 10_000)
    slip_bps = float(slippage * 10_000)

    if strategy_id.startswith("C"):
        assert vol_policy is not None
        wc = list(warmup_closes or []) + [anchor]
        init_vol = causal_realized_vol_1h(wc, vol_policy.vol_window_hours, vol_policy.reference_vol_1h)
        init_hw = adaptive_half_width(init_vol, vol_policy)
        cfg = make_grid_config(
            anchor, half_width_pct=init_hw, max_cash_committed=float(capital),
            fee_bps=fee_bps, slippage_bps=slip_bps,
        )

        def grid_factory(*a, **kw):
            return VolatilityAdaptiveGrid(*a, vol_policy=vol_policy, warmup_closes=wc, **kw)
    else:
        init_hw = 0.01
        cfg = make_grid_config(
            anchor, half_width_pct=init_hw, max_cash_committed=float(capital),
            fee_bps=fee_bps, slippage_bps=slip_bps,
        )
        grid_factory = None

    result, nav_df, trades_df, fifo_full, life = _paired_execution_artifacts(
        out_dir, cleanup_dir=cleanup_dir, bars=bars, config=cfg, rules=rules,
        capital=capital, fee_rate=fee_rate, slippage=slippage, participation=participation,
        interval="1h", market=Market.BINANCE_USDM, instrument_id="NVDAUSDT",
        scenario=scenario, synthetic_capacity=synthetic_capacity, research_wal=True,
        account_id=account_id, grid_factory=grid_factory, provenance=provenance)
    fifo = fifo_full["summary"]

    if abs(float(fifo["reconciliation_residual"])) > 1e-8:
        raise ValueError(f"FIFO reconciliation residual {fifo['reconciliation_residual']} for {account_id}")

    cap_f = float(capital)
    window_start = parse_utc(bars[0]["time"])
    window_end = parse_utc(bars[-1]["time"]) + timedelta(hours=1)
    w_funding = [e for e in (funding_events or []) if window_start <= e[0] < window_end]

    fees_usdt = float(fifo["actual_fees"])
    slippage_usdt = float(fifo["actual_slippage"])
    trade_net_pnl = float(fifo["strategy_net_pnl"])
    trade_gross_pnl = trade_net_pnl + fees_usdt + slippage_usdt
    unrealized_pnl = float(nav_df["unrealized"].iloc[-1])
    final_nav_ex_funding = float(nav_df["equity"].iloc[-1])

    orders = result.get("orders", {})
    submitted_orders = len(orders)
    filled_orders = sum(1 for o in orders.values() if float(o.get("cumulative_filled_quantity", 0)) > 0)
    fill_rate = (filled_orders / submitted_orders) if submitted_orders > 0 else 0.0
    mean_hold_h, max_hold_h = _fifo_holding_hours(fifo_full, trades_df, window_end)
    traded_notional = float(trades_df["trade_notional"].sum()) if not trades_df.empty else 0.0
    turnover_ratio = traded_notional / cap_f
    paused_inv_hours = int((nav_df["inventory"].gt(0) & nav_df["state"].eq("PAUSED")).sum())
    holding_hours = int(nav_df["inventory"].gt(0).sum())

    base_metrics = {
        "strategy_id": strategy_id,
        "execution_model": EXECUTION_MODEL_VERSION,
        "initial_half_width_pct": round(init_hw * 100.0, 4),
        "capital_usdt": cap_f,
        "anchor_price": round(anchor, 4),
        "end_price": round(float(bars[-1]["close"]), 4),
        "underlying_return_pct": round((float(bars[-1]["close"]) / anchor - 1.0) * 100.0, 4),
        "trade_gross_pnl_usdt": round(trade_gross_pnl, 8),
        "fees_usdt": round(fees_usdt, 8),
        "slippage_usdt": round(slippage_usdt, 8),
        "trade_net_pnl_usdt": round(trade_net_pnl, 8),
        "risk_budget_return_ex_funding_pct": round(trade_net_pnl / cap_f * 100.0, 4),
        "final_nav_ex_funding_usdt": round(final_nav_ex_funding, 8),
        "unrealized_pnl_usdt": round(unrealized_pnl, 8),
        "max_drawdown_ex_funding_pct": round(float(nav_df["drawdown"].max()) * 100.0, 4),
        "submitted_orders": submitted_orders,
        "filled_orders": filled_orders,
        "fills_count": int(len(trades_df)),
        "order_fill_rate": round(fill_rate, 4),
        "grid_cycles": int(fifo["grid_cycles"]),
        "mean_holding_hours": round(mean_hold_h, 4),
        "max_holding_hours": round(max_hold_h, 4),
        "holding_hours": holding_hours,
        "holding_time_fraction": round(holding_hours / max(1, len(nav_df)), 4),
        "paused_with_inventory_hours": paused_inv_hours,
        "residual_inventory": float(fifo["residual_inventory"]),
        "traded_notional_usdt": round(traded_notional, 6),
        "turnover_ratio": round(turnover_ratio, 4),
        "mean_notional_usdt": round(float(nav_df["net_exposure"].mean()), 4),
        "max_notional_usdt": round(float(nav_df["net_exposure"].max()), 4),
        "max_committed_usdt": round(float(nav_df["committed"].max()), 4),
        "final_state": life["final_state"],
        "final_state_reason": str(nav_df["state_reason"].iloc[-1]) if pd.notna(nav_df["state_reason"].iloc[-1]) else "",
        "fifo_reconciliation_residual": float(fifo["reconciliation_residual"]),
    }

    out: dict[str, dict[str, Any]] = {}
    for ov_key, f_scale, const_bps, sw_bps in overlays:
        funding_pnl, dd_with_funding, funded_equity = compute_funding_overlay_series(
            nav_df, trades_df, capital=cap_f, funding_events=w_funding,
            funding_scale=f_scale, constant_hourly_bps=const_bps, regime_switch_bps=sw_bps,
        )
        bh = compute_equal_bh_benchmark(
            bars, qty=0.04, capital=cap_f, funding_events=w_funding,
            funding_scale=f_scale, constant_hourly_bps=const_bps, regime_switch_bps=sw_bps,
        )
        final_net_pnl = trade_net_pnl + funding_pnl
        out[ov_key] = dict(
            base_metrics,
            funding_pnl_usdt=round(funding_pnl, 8),
            final_net_pnl_usdt=round(final_net_pnl, 8),
            risk_budget_return_with_funding_pct=round(final_net_pnl / cap_f * 100.0, 4),
            final_nav_with_funding_usdt=round(float(funded_equity.iloc[-1]), 8),
            max_drawdown_with_funding_pct=round(dd_with_funding * 100.0, 4),
            bh_net_pnl_with_funding_usdt=round(bh["bh_net_pnl_with_funding_usdt"], 8),
            bh_return_with_funding_pct=round(bh["bh_return_with_funding_pct"], 4),
            excess_vs_equal_bh_usdt=round(final_net_pnl - bh["bh_net_pnl_with_funding_usdt"], 8),
            excess_vs_equal_bh_pct=round((final_net_pnl - bh["bh_net_pnl_with_funding_usdt"]) / cap_f * 100.0, 4),
            excess_vs_equal_bh_ex_funding_usdt=round(trade_net_pnl - bh["bh_gross_pnl_usdt"], 8),
        )

    if cleanup_dir and out_dir.exists():
        for p in sorted(out_dir.rglob("*"), reverse=True):
            if p.is_file():
                p.unlink()
            elif p.is_dir():
                p.rmdir()
        out_dir.rmdir()
    return out
