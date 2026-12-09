"""Synthetic regressions for funded USD-M execution and native release contracts."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import json
from pathlib import Path
import numpy as np
import pandas as pd
import pytest
from factorlab.dataset.identity import file_hash
from factorlab.integrations.binance_futures_trading.azure_strategy_deploy import cycle as s03_cycle
from factorlab.integrations.binance_futures_trading.champion_release_adapter import adapt_selection, build_s03_release_envelope, EXECUTION as BINANCE_EXECUTION
from factorlab.integrations.binance_futures_trading.strategy_package import DECISION_INTERFACE, install_package
from factorlab.research.binance_perpetual import (FUNDING_TIE_RULE, CollateralDepletedError,
    run_risk_stress_suite, simulate_binance_candidate, validate_funding_coverage, validate_execution_common)
from factorlab.research.champion import SelectionPolicy
from factorlab.strategies.loader import LoadedStrategy
REPO_ROOT = Path(__file__).resolve().parents[2]
STRAT_DIR = REPO_ROOT / "src" / "factorlab" / "strategies" / "binance_usdm"


def _write_json(path, value):
    Path(path).write_text(json.dumps(value, allow_nan=False), encoding="utf-8")


def _read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _execution_common(*, execution_lifecycle="F11_F08_FULL_LIFECYCLE", exit_profile="IDEAL_LIMIT_FILL"):
    return {
            "symbol": "NVDAUSDT",
            "execution": BINANCE_EXECUTION,
            "market": "BINANCE_USDM",
            "interval": "1h",
            "position_mode": "ONE_WAY_LONG_ONLY",
            "order_type": "LIMIT",
            "leverage": 1,
            "initial_cash": 10.0,
            "demo_live_cap_usdt": 7.0,
            "max_weight": 1.0,
            "fee_bps": 3.0,
            "slippage_bps": 2.0,
            "participation": 0.01,
            "funding_mode": "historical_events",
            "funding_tie_rule": FUNDING_TIE_RULE,
            "execution_lifecycle": execution_lifecycle,
            "exit_profile": exit_profile,
            "limit_buffer_bps": 20.0,
            "rules": {
                "min_notional": "5",
                "step_size": "0.01",
                "tick_size": "0.01",
                "min_quantity": "0.01",
                "quantity_unit": "0.04",
                "max_quantity": "0.04",
            },
            "guardrails": {
                "max_open_orders": 1,
                "percent_price_down": 0.97,
                "percent_price_up": 1.03,
                "exit_reprice_seconds": 180,
                "exit_max_attempts": 5,
                "max_loss_ratio": 0.25,
                "total_orders": 200,
                "total_notional": 2000.0,
                "window_orders": 20,
                "window_seconds": 10800,
            },
            "price_basis": "synthetic 1h trade close with adverse slippage (software protocol test)",
            "rule_boundary_note": "SYNTHETIC_PROTOCOL_ACCEPTANCE_ONLY",
        }

def _make_synthetic_dataset(
    root: Path,
    *,
    days: int = 120,
    drift_hourly: float = 0.0005,
    vol_hourly: float = 0.0012,
    funding_rate_8h: str = "0.00005",
    seed: int = 101,
    volume: float = 5000.0,
    start_dt: datetime | None = None,
) -> tuple[Path, Path, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    start = start_dt or datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
    hours = days * 24
    times = [start + timedelta(hours=i) for i in range(hours)]
    # Smooth deterministic + small noise uptrend so momentum/dual-MA have clear positive signal
    rets = drift_hourly + vol_hourly * np.sin(np.arange(hours) * 0.08) + rng.normal(0.0, vol_hourly * 0.25, hours)
    closes = 140.0 * np.cumprod(1.0 + rets)
    opens = np.r_[140.0, closes[:-1]]
    highs = np.maximum(opens, closes) * 1.002
    lows = np.minimum(opens, closes) * 0.998
    df = pd.DataFrame(
        {
            "open_time": pd.to_datetime(times, utc=True),
            "symbol": "NVDAUSDT",
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": float(volume),
        }
    )
    bars_path = root / "nvda_synth.parquet"
    df.to_parquet(bars_path, index=False)

    funding_rows = []
    for idx in range(0, hours, 8):
        t = times[idx] + timedelta(milliseconds=1)
        funding_rows.append(
            {
                "symbol": "NVDAUSDT",
                "fundingTime": int(round(t.timestamp() * 1000)),
                "time": t.isoformat(),
                "markPrice": f"{closes[idx]:.4f}",
                "fundingRate": funding_rate_8h,
                "rateType": "Regular",
            }
        )
    funding_path = root / "nvda_synth_funding.json"
    _write_json(funding_path, funding_rows)
    return bars_path, funding_path, df

def test_r10_funding_tie_rule_never_uses_post_fill_inventory(tmp_path):
    """Exact-tie funding at BUY close pays zero; exact-tie funding at SELL close pays pre-sell qty."""
    start = datetime(2025, 6, 1, 0, 0, tzinfo=timezone.utc)
    # 60h synthetic bars: flat -> up (triggers CloseMomentum BUY at bar 1, fills at bar 2 close) -> down (triggers SELL at bar 2, fills at bar 3 close)
    closes = [150.0, 152.0, 151.0] + [151.0] * 57
    stage_bars = [
        {
            "id": f"hour-{i}",
            "time": (start + timedelta(hours=i)).isoformat(),
            "open": closes[i],
            "high": closes[i] * 1.001,
            "low": closes[i] * 0.999,
            "close": closes[i],
            "price": closes[i],
            "volume": 5000,
            "completed_bar": True,
        }
        for i in range(len(closes))
    ]
    # Exact tie funding events right at bar 2 close (when BUY fills) and bar 3 close (when SELL fills)
    t_buy_close = start + timedelta(hours=3, microseconds=-1)  # bar 2 close
    t_sell_close = start + timedelta(hours=4, microseconds=-1)  # bar 3 close
    rate = D("0.00229669")
    funding_events = [
        (t_buy_close, D("151.0"), rate, "SyntheticTie"),
        (t_sell_close, D("151.0"), rate, "SyntheticTie"),
    ]
    src = STRAT_DIR / "close_momentum_usdm.py"
    cand = {
        "candidate_id": "c-tie-test",
        "strategy_id": "CLOSE_MOMENTUM",
        "class_name": "CloseMomentumUsdmStrategy",
        "code_version": file_hash(src),
        "parameters": {"symbol": "NVDAUSDT", "interval_seconds": 3600, "lookback": 1, "weight": 0.90, "threshold_bps": 0.0},
    }
    bars_path, funding_path, _ = _make_synthetic_dataset(tmp_path, days=5)
    common = _execution_common()
    policy = SelectionPolicy(periods_per_year=365, min_oos_days=2, block_days=1, min_tail_observations=1, resamples=100)

    res = simulate_binance_candidate(
        cand,
        source_path=src,
        stage_bars=stage_bars,
        warmup_bars=[],
        train_bars=stage_bars,
        funding_events=funding_events,
        common=common,
        policy=policy,
        account_id="tie-check",
    )
    trades = res["trades"]
    assert len(trades) == 2
    assert trades.iloc[0]["side"] == "BUY"
    assert trades.iloc[1]["side"] == "SELL"
    qty = D(str(trades.iloc[0]["executed_shares"]))
    # BUY filled at t_buy_close -> pays 0 at t_buy_close; SELL filled at t_sell_close -> pays full qty at t_sell_close!
    expected_funding = float(-qty * D("151.0") * rate)
    assert res["metrics"]["funding_pnl_usdt"] == pytest.approx(expected_funding, abs=1e-7)
    assert res["metrics"]["funding_reconciliation_residual"] < 1e-7
    assert res["metrics"]["equity_reconciliation_residual"] < 1e-7

def test_partial_fill_and_unfilled_exit_failure_accounting(tmp_path):
    bars_path, funding_path, _ = _make_synthetic_dataset(tmp_path, days=10, drift_hourly=0.0, vol_hourly=0.008, seed=7)
    cfg = dict(common=_execution_common(exit_profile="LIMITED_CAPACITY_PARTIAL"))
    df = pd.read_parquet(bars_path)
    stage_bars = [
        {
            "id": f"hour-{i}",
            "time": pd.Timestamp(r.open_time).isoformat(),
            "open": float(r.open),
            "high": float(r.high),
            "low": float(r.low),
            "close": float(r.close),
            "price": float(r.close),
            "volume": int(r.volume),
            "completed_bar": True,
        }
        for i, r in enumerate(df.itertuples(index=False))
    ]
    src = STRAT_DIR / "fixed_grid.py"
    cand = {
        "candidate_id": "c-partial",
        "strategy_id": "FIXED_GRID",
        "class_name": "FixedGridCandidate",
        "code_version": file_hash(src),
        "parameters": {"symbol": "NVDAUSDT", "interval_seconds": 3600, "half_width_pct": 0.005, "order_ttl": 100, "breakout": "pause"},
    }
    policy = SelectionPolicy(periods_per_year=365, min_oos_days=2, block_days=1, min_tail_observations=1, resamples=100)
    res_partial = simulate_binance_candidate(
        cand,
        source_path=src,
        stage_bars=stage_bars,
        warmup_bars=[],
        train_bars=stage_bars,
        funding_events=[],
        common=cfg["common"],
        policy=policy,
        account_id="partial-test",
    )
    assert res_partial["metrics"]["partial_fill_events"] > 0
    assert res_partial["metrics"]["equity_reconciliation_residual"] < 1e-7

    # Now verify UNFILLED_EXIT_TIMEOUT with sharp drop records exit attempts / residual inventory
    cfg_unfilled = dict(common=_execution_common(exit_profile="UNFILLED_EXIT_TIMEOUT"))
    res_unfilled = simulate_binance_candidate(
        cand,
        source_path=src,
        stage_bars=stage_bars,
        warmup_bars=[],
        train_bars=stage_bars,
        funding_events=[],
        common=cfg_unfilled["common"],
        policy=policy,
        account_id="unfilled-test",
    )
    assert res_unfilled["metrics"]["equity_reconciliation_residual"] < 1e-7

def _hourly_bars_from_closes(closes: list[float], *, start: datetime | None = None, volumes: list[float] | None = None) -> list[dict]:
    t0 = start or datetime(2025, 6, 1, 0, 0, tzinfo=timezone.utc)
    vols = volumes if volumes is not None else [5000.0] * len(closes)
    out = []
    for i, (c, v) in enumerate(zip(closes, vols)):
        o = closes[i - 1] if i > 0 else c
        hi = max(o, c) * 1.001
        lo = min(o, c) * 0.999
        out.append(
            {
                "id": f"hour-{i}",
                "time": (t0 + timedelta(hours=i)).isoformat(),
                "open": float(o),
                "high": float(hi),
                "low": float(lo),
                "close": float(c),
                "price": float(c),
                "volume": float(v),
                "completed_bar": True,
            }
        )
    return out

@pytest.mark.parametrize('reduced', [False, True])
def test_partial_entry_requote_refreshes_budget_and_reduced_target(tmp_path, monkeypatch, reduced):
    from factorlab.strategies.binance_usdm.dual_ma_usdm import DualMAUsdmStrategy
    from factorlab.strategies.protocol import Decision
    import factorlab.research.binance_perpetual as engine

    def decide(self, event, state):
        count = state.get('count', 0)
        weight = D('0.3') if reduced and count >= 1 else D('0.9')
        return Decision(target_weight=weight, state={'count': count + 1})

    monkeypatch.setattr(DualMAUsdmStrategy, 'decide', decide)
    monkeypatch.setattr(engine, '_load_class', lambda *args: DualMAUsdmStrategy)
    bars_path, funding_path, _ = _make_synthetic_dataset(tmp_path, days=4)
    common = _execution_common()
    common['rules'].update(min_notional='0.1', max_quantity='0.2', quantity_unit='0.1')
    bars = _hourly_bars_from_closes([100., 99.] + [99.] * 46,
                                    volumes=[5000., 2.] + [5000.] * 46)
    source = STRAT_DIR / 'dual_ma_usdm.py'
    candidate = dict(candidate_id='refresh', strategy_id='DUAL_MA',
                     class_name='DualMAUsdmStrategy', code_version=file_hash(source),
                     parameters=dict(symbol='NVDAUSDT', interval_seconds=3600,
                                     fast_window=2, slow_window=4, max_weight=.9))
    result = simulate_binance_candidate(candidate, source_path=source, stage_bars=bars,
        warmup_bars=[], train_bars=bars, funding_events=[], common=common,
        policy=SelectionPolicy(periods_per_year=365, min_oos_days=2, block_days=1,
                               min_tail_observations=1, resamples=100), account_id='refresh')
    assert result['telemetry']['partial_fill_events'] >= 1
    assert result['telemetry']['canceled_orders'] >= 1
    bought = result['trades'].loc[result['trades'].side == 'BUY', 'executed_shares'].sum()
    assert float(bought) == pytest.approx(.03 if reduced else .09)
    assert float(result['hourly']['inventory'].max()) <= (.03 if reduced else .09) + 1e-9

def test_f3_halt_cancels_partially_filled_open_buy_even_on_hold_signal(tmp_path):
    """F3 P1: Partially filled BUY (0.03 filled, 0.01 open) must be canceled upon risk halt
    even when DualMA returns target_weight=None (HOLD), so bar t+1 cannot fill remaining 0.01."""
    bars_path, funding_path, _ = _make_synthetic_dataset(tmp_path, days=4)
    common = _execution_common()
    common["guardrails"]["max_loss_ratio"] = 0.02  # 0.20 USDT max loss on 10 USDT equity
    common["limit_buffer_bps"] = 20.0
    policy = SelectionPolicy(periods_per_year=365, min_oos_days=2, block_days=1, min_tail_observations=1, resamples=100)

    # Bar 0..5: crossover triggers BUY on bar 5 (DualMA fast=2, slow=4, buy_limit ~154.39)
    # Bar 6: close=154.0, volume=3 -> 1% participation = 0.03 partial fill at ~154.10; 0.01 remains OPEN!
    # Bar 7: close=145.0, volume=0 -> MTM loss = 0.03 * (145 - 154.10) = -0.273 USDT >= 0.20 max_loss -> HALTS!
    #        DualMA emits target_weight=None (HOLD) on bar 7; WITHOUT F3 fix, 0.01 stays open and fills on bar 8!
    # Bar 8..55: close=145.0, volume=5000 -> WITH F3 fix, remaining 0.01 was canceled on bar 7 halt -> ZERO fill!
    closes = [150.0, 150.0, 150.0, 150.0, 149.0, 154.0, 154.0, 145.0, 145.0] + [145.0] * 48
    volumes = [5000.0] * 6 + [3.0, 0.0] + [5000.0] * 49
    stage_bars = _hourly_bars_from_closes(closes, volumes=volumes)
    src = STRAT_DIR / "dual_ma_usdm.py"
    cand = {
        "candidate_id": "c-f3-partial",
        "strategy_id": "DUAL_MA",
        "class_name": "DualMAUsdmStrategy",
        "code_version": file_hash(src),
        "parameters": {"symbol": "NVDAUSDT", "interval_seconds": 3600, "fast_window": 2, "slow_window": 4, "max_weight": 0.90},
    }

    res = simulate_binance_candidate(
        cand,
        source_path=src,
        stage_bars=stage_bars,
        warmup_bars=[],
        train_bars=stage_bars,
        funding_events=[],
        common=common,
        policy=policy,
        account_id="f3-halt-cancel",
    )
    assert res["telemetry"]["halted"] is True
    assert res["telemetry"]["canceled_orders"] >= 1
    buys = res["trades"][res["trades"]["side"] == "BUY"]
    # Only the 0.03 partial fill before halt may occur; remaining 0.01 MUST be canceled on halt.
    assert float(buys["executed_shares"].sum()) == pytest.approx(0.03, abs=1e-9)
    assert float(res["hourly"]["inventory"].max()) == pytest.approx(0.03, abs=1e-9)

    # Now verify funding-induced halt + explicit cancel-fill race mode:
    # Bar 6 fills 0.03 partial BUY; bar 7 has a funding event hitting max_loss right before bar 7 matching
    # (bar 7 has volume=5000). Without race: bar 7 cancels 0.01 before match (0.03 total).
    # With cancel_fill_race=True: race fill on bar 7 books honestly (0.04 total) without forging zero.
    t0 = datetime(2025, 6, 1, 0, 0, tzinfo=timezone.utc)
    race_closes = [150.0, 150.0, 150.0, 150.0, 149.0, 154.0, 154.0, 154.0, 154.0] + [154.0] * 48
    race_volumes = [5000.0] * 6 + [3.0, 5000.0] + [5000.0] * 49
    race_bars = _hourly_bars_from_closes(race_closes, start=t0, volumes=race_volumes)
    # 0.03 * 154 * 0.05 = 0.231 USDT funding drain at bar 7 close (>= 0.20 max_loss)
    race_funding = [(t0 + timedelta(hours=8, microseconds=-1), D("154.0"), D("0.05"), "SyntheticHalt")]

    res_fund_halt = simulate_binance_candidate(
        cand,
        source_path=src,
        stage_bars=race_bars,
        warmup_bars=[],
        train_bars=race_bars,
        funding_events=race_funding,
        common=common,
        policy=policy,
        account_id="f3-fund-halt",
        cancel_fill_race=False,
    )
    assert res_fund_halt["telemetry"]["halted"] is True
    assert float(res_fund_halt["trades"][res_fund_halt["trades"]["side"] == "BUY"]["executed_shares"].sum()) == pytest.approx(0.03, abs=1e-9)

    res_race = simulate_binance_candidate(
        cand,
        source_path=src,
        stage_bars=race_bars,
        warmup_bars=[],
        train_bars=race_bars,
        funding_events=race_funding,
        common=common,
        policy=policy,
        account_id="f3-halt-race",
        cancel_fill_race=True,
    )
    assert res_race["telemetry"]["halted"] is True
    assert res_race["telemetry"]["cancel_fill_race_mode"] is True
    buys_race = res_race["trades"][res_race["trades"]["side"] == "BUY"]
    assert float(buys_race["executed_shares"].sum()) == pytest.approx(0.04, abs=1e-9)
    assert res_race["metrics"]["equity_reconciliation_residual"] < 1e-7

def test_f3_halt_preserves_reduce_only_sell_and_never_resets_on_rebound(tmp_path):
    """F3 P1: Risk halt cancels open entry BUYs, NEVER cancels reduce-only SELL exits, and never resets on rebound."""
    bars_path, funding_path, _ = _make_synthetic_dataset(tmp_path, days=4)
    common = _execution_common(exit_profile="DELAYED_EXIT_FILL")
    common["guardrails"]["max_loss_ratio"] = 0.02
    policy = SelectionPolicy(periods_per_year=365, min_oos_days=2, block_days=1, min_tail_observations=1, resamples=100)

    # CloseMomentum lookback=1: bar 1 rises (152) -> submits BUY (buy_limit ~152.39); bar 2 stays 152 -> fills 0.04;
    # bar 3 drops sharply to 140 -> MTM loss = 0.04 * (140 - 152.10) = -0.484 >= 0.20 max_loss -> HALTS + triggers
    # reduce-only SELL; rebound on bar 6..53 must NOT allow any new BUY!
    closes = [150.0, 152.0, 152.0, 140.0, 140.0, 140.0] + [160.0 + i * 0.5 for i in range(48)]
    stage_bars = _hourly_bars_from_closes(closes)
    src = STRAT_DIR / "close_momentum_usdm.py"
    cand = {
        "candidate_id": "c-f3-sell-keep",
        "strategy_id": "CLOSE_MOMENTUM",
        "class_name": "CloseMomentumUsdmStrategy",
        "code_version": file_hash(src),
        "parameters": {"symbol": "NVDAUSDT", "interval_seconds": 3600, "lookback": 1, "weight": 0.90, "threshold_bps": 0.0},
    }
    res = simulate_binance_candidate(
        cand,
        source_path=src,
        stage_bars=stage_bars,
        warmup_bars=[],
        train_bars=stage_bars,
        funding_events=[],
        common=common,
        policy=policy,
        account_id="f3-sell-preserve",
    )
    assert res["telemetry"]["halted"] is True
    buys = res["trades"][res["trades"]["side"] == "BUY"]
    sells = res["trades"][res["trades"]["side"] == "SELL"]
    assert len(buys) == 1  # No new BUY after halt even during strong rebound
    assert len(sells) == 1  # Reduce-only SELL was preserved and executed cleanly
    assert res["metrics"]["residual_inventory"] == pytest.approx(0.0, abs=1e-9)

def test_f6_exit_failure_metrics_do_not_inflate_with_window_duration(tmp_path):
    """F6 P2: Extending an UNFILLED_EXIT_TIMEOUT window from 48h to 72h must NOT inflate
    exit_lifecycle_count, failed_exit_lifecycle_count, exit_order_attempt_count, or exit_failure_ratio."""
    bars_path, funding_path, _ = _make_synthetic_dataset(tmp_path, days=4)
    common = _execution_common(exit_profile="UNFILLED_EXIT_TIMEOUT")
    policy = SelectionPolicy(periods_per_year=365, min_oos_days=2, block_days=1, min_tail_observations=1, resamples=100)

    # FixedGrid buys at ~148.5 then breaks below lower band (140.0) and stays flat -> single unfilled exit lifecycle.
    closes_72 = [150.0, 148.0, 140.0] + [140.0] * 69
    bars_72 = _hourly_bars_from_closes(closes_72)
    bars_48 = bars_72[:48]
    src = STRAT_DIR / "fixed_grid.py"
    cand = {
        "candidate_id": "c-f6-grid",
        "strategy_id": "FIXED_GRID",
        "class_name": "FixedGridCandidate",
        "code_version": file_hash(src),
        "parameters": {"symbol": "NVDAUSDT", "interval_seconds": 3600, "half_width_pct": 0.01, "order_ttl": 100, "breakout": "pause"},
    }

    res_48 = simulate_binance_candidate(
        cand, source_path=src, stage_bars=bars_48, warmup_bars=[], train_bars=bars_48,
        funding_events=[], common=common, policy=policy, account_id="f6-48h",
    )
    res_72 = simulate_binance_candidate(
        cand, source_path=src, stage_bars=bars_72, warmup_bars=[], train_bars=bars_72,
        funding_events=[], common=common, policy=policy, account_id="f6-72h",
    )
    m48, m72 = res_48["metrics"], res_72["metrics"]
    assert m48["exit_lifecycle_count"] == 1
    assert m72["exit_lifecycle_count"] == 1
    assert m48["failed_exit_lifecycle_count"] == 1
    assert m72["failed_exit_lifecycle_count"] == 1
    assert m48["exit_failure_ratio"] == pytest.approx(1.0)
    assert m72["exit_failure_ratio"] == pytest.approx(1.0)
    assert m48["exit_order_attempt_count"] == m72["exit_order_attempt_count"]
    assert m48["failed_exit_order_attempt_count"] == m72["failed_exit_order_attempt_count"]
    # Polling checks grow with window duration but are strictly separated from exit failure ratio!
    assert m72["exit_status_poll_checks"] > m48["exit_status_poll_checks"]

def test_f7_stress_suite_distinguishes_program_exceptions_from_collateral_depletion(tmp_path, monkeypatch):
    """F7 P2: Non-financial exceptions must report SIMULATION_FAILED with net_return=None,
    NEVER COLLATERAL_DEPLETED / -1.0; genuine ledger depletion reports COLLATERAL_DEPLETED."""
    from factorlab.research import binance_perpetual as bp

    policy = SelectionPolicy(periods_per_year=365, min_oos_days=2, block_days=1, min_tail_observations=1, resamples=100)
    orig_batch = bp.run_simulations_batch
    monkeypatch.setattr(bp, "run_simulations_batch", lambda tasks: orig_batch(tasks, max_workers=1))

    # Case 1: Non-financial ValueError (code checksum mismatch)
    monkeypatch.setattr(
        bp,
        "simulate_binance_candidate",
        lambda **kwargs: (_ for _ in ()).throw(ValueError("strategy code checksum mismatch: injected")),
    )
    res_err = run_risk_stress_suite(
        [(dict(candidate_id="c-err", strategy_id="CASH"), Path("unused"))],
        stage_bars=[], warmup_bars=[], train_bars=[], funding_events=[], common={}, policy=policy,
        regimes=[(f"synthetic-{i}", None, None) for i in range(4)],
    )
    assert res_err["summary"]["simulation_failed_runs"] == 4
    assert res_err["summary"]["collateral_depleted_runs"] == 0
    for row in res_err["results"]:
        assert row["status"] == "SIMULATION_FAILED"
        assert row["error_type"] == "ValueError"
        assert "checksum mismatch" in row["detail"]
        assert row["net_return"] is None
        assert row["max_drawdown"] is None
        assert row["cvar_95"] is None

    # Case 2: Genuine authoritative ledger depletion (CollateralDepletedError)
    monkeypatch.setattr(
        bp,
        "simulate_binance_candidate",
        lambda **kwargs: (_ for _ in ()).throw(
            CollateralDepletedError("authoritative PaperBroker ledger equity depleted (<= 0)", final_equity=-0.05)
        ),
    )
    res_dep = run_risk_stress_suite(
        [(dict(candidate_id="c-dep", strategy_id="FIXED_GRID"), Path("unused"))],
        stage_bars=[], warmup_bars=[], train_bars=[], funding_events=[], common={}, policy=policy,
        regimes=[(f"synthetic-{i}", None, None) for i in range(4)],
    )
    assert res_dep["summary"]["collateral_depleted_runs"] == 4
    assert res_dep["summary"]["simulation_failed_runs"] == 0
    for row in res_dep["results"]:
        assert row["status"] == "COLLATERAL_DEPLETED"
        assert row["net_return"] == -1.0
        assert row["max_drawdown"] == 1.0

def test_f8_and_f9_funding_coverage_and_true_ohlcv_export_fidelity(tmp_path):
    """F8 & F9 P2: Missing tail funding fails closed; observed 0.0 funding passes;
    exported OHLCV preserves real open!=close and fractional volume (never overwrites open=close)."""
    bars_path, funding_path, df = _make_synthetic_dataset(tmp_path, days=30, funding_rate_8h="0.00000000")
    bars_list = [{"time": pd.Timestamp(t).isoformat()} for t in df["open_time"]]
    raw_funding = _read_json(funding_path)
    full_events = [
        (datetime.fromisoformat(r["time"]), D(r["markPrice"]), D(r["fundingRate"]), r["rateType"])
        for r in raw_funding
    ]
    # Full stream with genuine 0.0 funding rates MUST pass and count zero_rate_events
    cov = validate_funding_coverage(bars_list, full_events)
    assert cov["complete"] is True
    assert cov["zero_rate_events"] == len(full_events)

    # Truncating last 13 days of funding MUST fail closed (F8)
    truncated_events = full_events[:-39]
    with pytest.raises(ValueError, match="incomplete funding coverage at tail"):
        validate_funding_coverage(bars_list, truncated_events)

    # Internal 48h funding gap MUST fail closed (F8)
    gapped_events = full_events[:10] + full_events[18:]
    with pytest.raises(ValueError, match="internal gap"):
        validate_funding_coverage(bars_list, gapped_events)

    # Verify load_binance_bars_and_funding preserves exact fractional volume & open!=close (F9)
    from factorlab.research.binance_perpetual import load_binance_bars_and_funding
    df_frac = df.copy()
    df_frac["volume"] = 1234.56
    frac_path = tmp_path / "frac.parquet"
    df_frac.to_parquet(frac_path, index=False)
    loaded_bars, _ = load_binance_bars_and_funding(frac_path.read_bytes(), funding_path.read_bytes(), symbol="NVDAUSDT")
    assert any(b["open"] != b["close"] for b in loaded_bars)
    assert loaded_bars[0]["volume"] == pytest.approx(1234.56)




@pytest.mark.parametrize("field,value", [
    ("leverage", 2), ("position_mode", "LONG_SHORT"), ("order_type", "MARKET"),
    ("funding_tie_rule", "post_fill_inventory"), ("execution_lifecycle", "MAGIC"),
])
def test_execution_common_rejects_unsupported_contract(field, value):
    common = _execution_common()
    validate_execution_common(common)
    common[field] = value
    with pytest.raises(ValueError):
        validate_execution_common(common)


def test_financial_metrics_contract():
    source = STRAT_DIR / "close_momentum_usdm.py"
    candidate = dict(candidate_id="metrics", strategy_id="CLOSE_MOMENTUM",
        class_name="CloseMomentumUsdmStrategy", code_version=file_hash(source),
        parameters=dict(symbol="NVDAUSDT", interval_seconds=3600, lookback=1, weight=.9))
    bars = _hourly_bars_from_closes([150 + i * .1 for i in range(240)])
    result = simulate_binance_candidate(candidate, source_path=source, stage_bars=bars,
        warmup_bars=[], train_bars=bars, funding_events=[], common=_execution_common(),
        policy=SelectionPolicy(periods_per_year=365, min_oos_days=2, block_days=1,
            min_tail_observations=1, resamples=100), account_id="metrics")
    metrics = result["metrics"]
    for key in ("net_return", "max_drawdown", "sharpe", "sortino", "var_95", "cvar_95",
        "daily_loss_probability", "fill_rate", "turnover_ratio", "funding_erosion_pct",
        "holding_hours", "capital_utilization", "residual_inventory", "exit_failure_ratio",
        "exit_lifecycle_count", "failed_exit_lifecycle_count", "exit_order_attempt_count",
        "failed_exit_order_attempt_count", "exit_status_poll_checks"):
        assert key in metrics
        if key != "sortino":
            assert metrics[key] is not None


def _release_fixture():
    from dataclasses import asdict
    from factorlab.strategies.binance_usdm.close_momentum_usdm import CloseMomentumUsdmStrategy
    source = STRAT_DIR / "close_momentum_usdm.py"
    instance = CloseMomentumUsdmStrategy()
    candidate = dict(candidate_id="authored-native", strategy_id="CLOSE_MOMENTUM",
        code_version=file_hash(source), parameters=instance.normalized_parameters(),
        strategy=dict(file=source.name))
    selection = dict(schema="FACTORLAB_CHAMPION_SELECTION_V1", study_id="native-release",
        version=1, promoted=True, selected=candidate, source_kind="REAL_CANDIDATE",
        financial_admission="FORMAL_ADMISSION_BLOCKED",
        common=dict(symbol="NVDAUSDT", execution=BINANCE_EXECUTION),
        decisions=[dict(candidate_id=candidate["candidate_id"], eligible=True, reasons=[])],
        candidates=[dict(candidate=candidate, status="OOS_QUALIFIED", stages=dict(test=dict(
            status="SUCCEEDED", run_id="authored-run", record_sha256="b" * 64)))])
    compatibility = {candidate["candidate_id"]: dict(s03_compatible=True,
        s03_entrypoint=instance.s03_entrypoint, s03_protocol=instance.s03_protocol,
        spec=asdict(instance.describe()))}
    return selection, compatibility


def test_native_release_package_and_s03_consumption(tmp_path):
    selection, compatibility = _release_fixture()
    inbox = tmp_path / "inbox"
    state = tmp_path / "state"
    state.mkdir()
    bundle = build_s03_release_envelope(selection, compatibility_by_id=compatibility,
        source_dir=STRAT_DIR, output_dir=inbox, code_commit="a" * 40)
    assert bundle["status"] == "PROMOTE_PACKAGE_BUILT_AND_VERIFIED"
    assert bundle["protocol"] == DECISION_INTERFACE
    assert bundle["interval_seconds"] == 3600
    assert bundle["execution_mode"] == "target"
    assert bundle["s03_adapter_result"]["decision"] == "PROMOTE"
    assert bundle["s03_adapter_result"]["qualified"] is True
    installed_dir, manifest = install_package(Path(bundle["archive_path"]), tmp_path / "releases")
    assert manifest["interface"] == DECISION_INTERFACE
    assert manifest["interval_seconds"] == 3600
    assert adapt_selection(selection, manifest)["package_id"] == manifest["package_id"]
    loaded = LoadedStrategy.from_strategy_package(installed_dir, manifest, trusted=True)
    assert loaded.spec.decision_kind == "target"
    assert list(loaded.spec.intervals) == [3600]
    result = s03_cycle(state, inbox)
    assert len(result) == 1 and result[0]["accepted"] is True


def test_nonpromoted_release_retains_champion(tmp_path):
    selection, _ = _release_fixture()
    selection["promoted"] = False
    selection["study_id"] = "reuse-guard"
    inbox = tmp_path / "inbox"
    state = tmp_path / "state"
    state.mkdir()
    build_s03_release_envelope(selection, compatibility_by_id={}, source_dir=STRAT_DIR,
        output_dir=inbox, code_commit="a" * 40)
    assert s03_cycle(state, inbox) == [
        {"file": "reuse-guard.candidate.json", "accepted": False, "reason": "RETAIN_CHAMPION"}]
