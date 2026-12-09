"""Causal funding-sensitive and volatility-adaptive grid execution engines."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import math
import statistics
from typing import Any

from factorlab.trading.fifo import D
from factorlab.trading.contracts import Side, ZERO
from .grid_execution import GridExecution
from .grid import GridConfig


def parse_utc(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)



@dataclass(frozen=True)
class FundingPolicy:
    candidate_id: str = "B5"
    lookback_hours: int = 24
    conservative: bool = True
    entry_max_bps_h: float = 0.50
    expected_hold_hours: float = 48.0
    min_net_margin_bps: float = 100.0
    exit_mode: str = "funding_bleed"  # "none" | "funding_bleed" | "net_margin"
    exit_bps_h: float | None = 1.00
    max_hold_hours: float | None = 72.0

    def __post_init__(self) -> None:
        if self.exit_mode not in {"none", "funding_bleed", "net_margin"}:
            raise ValueError(f"Unsupported exit_mode: {self.exit_mode}")
        if self.lookback_hours < 1:
            raise ValueError("lookback_hours must be >= 1")



def causal_funding_rate_bps_h(
    funding_events: list[tuple[datetime, Decimal, Decimal, str]],
    obs_utc: datetime,
    *,
    lookback_hours: int = 24,
    conservative: bool = True,
    _sorted_times: list[datetime] | None = None,
) -> tuple[float, int, float]:
    """Estimate current hourly funding rate (bps/h) using ONLY events <= obs_utc.

    Returns ``(estimated_bps_h, event_count_in_window, last_event_bps_h)``.
    Positive values mean longs pay shorts.
    """
    window_start = obs_utc - timedelta(hours=lookback_hours)
    if _sorted_times is not None:
        end_idx = bisect_right(_sorted_times, obs_utc)
        if end_idx == 0:
            return 0.0, 0, 0.0
        start_idx = bisect_right(_sorted_times, window_start, 0, end_idx)
        if start_idx >= end_idx:
            return 0.0, 0, 0.0
        total_bps = sum(float(funding_events[i][2]) * 10_000.0 for i in range(start_idx, end_idx))
        n_recent = end_idx - start_idx
        last_ev = funding_events[end_idx - 1]
        if end_idx >= 2:
            gap_h = max(1.0, min(8.0, (last_ev[0] - funding_events[end_idx - 2][0]).total_seconds() / 3600.0))
        else:
            gap_h = 8.0
    else:
        past_all = [ev for ev in funding_events if ev[0] <= obs_utc]
        if not past_all:
            return 0.0, 0, 0.0
        recent = [ev for ev in past_all if ev[0] > window_start]
        if not recent:
            # Decay gracefully if no settlement occurred inside lookback window.
            return 0.0, 0, 0.0
        total_bps = sum(float(ev[2]) * 10_000.0 for ev in recent)
        n_recent = len(recent)
        last_ev = past_all[-1]
        if len(past_all) >= 2:
            gap_h = max(1.0, min(8.0, (last_ev[0] - past_all[-2][0]).total_seconds() / 3600.0))
        else:
            gap_h = 8.0
    mean_bps_h = total_bps / float(lookback_hours)
    last_bps_h = float(last_ev[2]) * 10_000.0 / gap_h
    est = max(mean_bps_h, last_bps_h) if conservative else mean_bps_h
    return est, n_recent, last_bps_h



class FundingSensitiveGrid(GridExecution):
    """GridExecution subclass applying causal funding entry & exit gates."""

    def __init__(
        self,
        *args: Any,
        funding_policy: FundingPolicy,
        funding_events: list[tuple[datetime, Decimal, Decimal, str]],
        use_f11_limit_exit: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.funding_policy = funding_policy
        self.use_f11_limit_exit = bool(use_f11_limit_exit)
        # Pre-sort immutably by UTC timestamp; decision code filters <= obs_utc strictly.
        self._all_funding_events = sorted(funding_events, key=lambda e: e[0])
        self._all_funding_times = [e[0] for e in self._all_funding_events]
        self.buy_blocked = False
        self.last_funding_bps_h = 0.0
        self.entry_time_utc: datetime | None = None
        self.entry_price_dec: Decimal | None = None
        self.entry_time_unrecoverable: bool = False
        self.gate_events: list[dict[str, Any]] = []
        self.exit_reasons: list[str] = []
        self._recorded_exit_reasons: set[str] = set()
        self.funding_exit_triggers = 0
        self.blocked_hours = 0
        self.total_observed_hours = 0

    def _stage(self) -> FundingSensitiveGrid:
        staged = super()._stage()
        staged.gate_events = self.gate_events.copy()
        staged.exit_reasons = self.exit_reasons.copy()
        staged._recorded_exit_reasons = self._recorded_exit_reasons.copy()
        return staged

    def _subclass_checkpoint(self) -> dict[str, Any]:
        """Persist explicit FundingSensitiveGrid decision state in the authoritative checkpoint."""
        return {
            "schema_version": 1,
            "entry_time_utc": self.entry_time_utc.isoformat() if self.entry_time_utc is not None else None,
            "entry_price_dec": str(self.entry_price_dec) if self.entry_price_dec is not None else None,
            "entry_time_unrecoverable": bool(self.entry_time_unrecoverable),
            "buy_blocked": bool(self.buy_blocked),
            "last_funding_bps_h": float(self.last_funding_bps_h),
            "exit_reasons": list(self.exit_reasons),
            "funding_exit_triggers": int(self.funding_exit_triggers),
            "blocked_hours": int(self.blocked_hours),
            "total_observed_hours": int(self.total_observed_hours),
        }

    def _recover_entry_from_authoritative_events(
        self,
        broker: Any,
        store: Any,
        expected_inventory: Decimal,
    ) -> tuple[datetime | None, Decimal | None]:
        """Reconstruct open-lot entry timestamp/price strictly from authoritative Paper fill events.

        Returns ``(None, None)`` if authoritative events cannot reliably explain the current
        inventory (never fabricates ``now`` or zero age).
        """
        if expected_inventory <= ZERO or store is None or broker is None:
            return None, None
        filled_by_order: dict[str, Decimal] = {}
        running_inv = ZERO
        lot_open_time: datetime | None = None
        lot_open_price: Decimal | None = None
        orders_map = broker.state.orders
        for cursor, ev in store.order_events():
            prev_q = filled_by_order.get(ev.client_order_id, ZERO)
            delta = ev.cumulative_filled_quantity - prev_q
            filled_by_order[ev.client_order_id] = ev.cumulative_filled_quantity
            if delta <= ZERO:
                continue
            rec = orders_map.get(ev.client_order_id)
            if rec is None or rec.snapshot.intent.instrument_id != self.instrument_id:
                continue
            if self._baseline is not None and cursor <= self._baseline:
                continue
            side = rec.snapshot.intent.side
            if side == Side.BUY:
                if running_inv == ZERO:
                    lot_open_time = parse_utc(ev.event_time)
                    lot_open_price = ev.fill_price if ev.fill_price is not None else rec.snapshot.intent.limit_price
                running_inv += delta
            else:
                running_inv = max(ZERO, running_inv - delta)
                if running_inv == ZERO:
                    lot_open_time = None
                    lot_open_price = None
        if running_inv == expected_inventory and lot_open_time is not None:
            return lot_open_time, lot_open_price
        return None, None

    def _restore_subclass_checkpoint(self, state: Any, payload: dict[str, Any], broker: Any, store: Any) -> None:
        """Restore FundingSensitiveGrid explicit decision state with legacy checkpoint fallback."""
        sub = payload.get("subclass_state")
        inv = self.account.inventory if self.account is not None else ZERO
        if isinstance(sub, dict):
            raw_t = sub.get("entry_time_utc")
            raw_p = sub.get("entry_price_dec")
            self.entry_time_utc = parse_utc(raw_t) if raw_t is not None else None
            self.entry_price_dec = D(str(raw_p)) if raw_p is not None else None
            self.entry_time_unrecoverable = bool(sub.get("entry_time_unrecoverable", False))
            self.buy_blocked = bool(sub.get("buy_blocked", False))
            self.last_funding_bps_h = float(sub.get("last_funding_bps_h", 0.0))
            restored_reasons = [str(r) for r in sub.get("exit_reasons", [])]
            self.exit_reasons = restored_reasons
            self._recorded_exit_reasons = set(restored_reasons)
            self.funding_exit_triggers = int(sub.get("funding_exit_triggers", 0))
            self.blocked_hours = int(sub.get("blocked_hours", 0))
            self.total_observed_hours = int(sub.get("total_observed_hours", 0))
            if inv == ZERO:
                self.entry_time_utc = None
                self.entry_price_dec = None
                self.entry_time_unrecoverable = False
            elif self.entry_time_utc is None:
                rec_t, rec_p = self._recover_entry_from_authoritative_events(broker, store, inv)
                if rec_t is not None:
                    self.entry_time_utc = rec_t
                    if self.entry_price_dec is None:
                        self.entry_price_dec = rec_p
                    self.entry_time_unrecoverable = False
                else:
                    self.entry_time_unrecoverable = True
            return

        # Legacy checkpoint without subclass_state: never fabricate current time or zero age.
        if inv == ZERO:
            self.entry_time_utc = None
            self.entry_price_dec = None
            self.entry_time_unrecoverable = False
        else:
            rec_t, rec_p = self._recover_entry_from_authoritative_events(broker, store, inv)
            if rec_t is not None:
                self.entry_time_utc = rec_t
                self.entry_price_dec = rec_p
                self.entry_time_unrecoverable = False
            else:
                self.entry_time_utc = None
                self.entry_price_dec = None
                self.entry_time_unrecoverable = True

    def deployment(self) -> dict[str, Any]:
        extra: dict[str, Any] = {
            "r10_strategy": "B_FUNDING_SENSITIVE_GRID",
            "funding_policy": asdict(self.funding_policy),
            "funding_events": list(self._all_funding_events),
        }
        if self.use_f11_limit_exit:
            extra["use_f11_limit_exit"] = True
        return super().deployment() | extra

    def _grid_gross_spread_bps(self) -> float:
        if len(self.prices) < 2 or self.prices[0] <= 0:
            return 0.0
        return (float(self.prices[-1]) - float(self.prices[0])) / float(self.prices[0]) * 10_000.0

    def _roundtrip_tx_bps(self) -> float:
        return 2.0 * (float(self.config.fee_bps) + float(self.config.slippage_bps))

    def _evaluate_entry_block(self, obs_utc: datetime) -> tuple[bool, float, float, str]:
        p = self.funding_policy
        est_bps_h, n_ev, _ = causal_funding_rate_bps_h(
            self._all_funding_events,
            obs_utc,
            lookback_hours=p.lookback_hours,
            conservative=p.conservative,
            _sorted_times=self._all_funding_times,
        )
        gross_bps = self._grid_gross_spread_bps()
        tx_bps = self._roundtrip_tx_bps()
        expected_funding_bps = max(0.0, est_bps_h) * float(p.expected_hold_hours)
        expected_net_margin_bps = gross_bps - tx_bps - expected_funding_bps

        if est_bps_h > p.entry_max_bps_h:
            return True, est_bps_h, expected_net_margin_bps, "HIGH_FUNDING_RATE"
        if expected_net_margin_bps < p.min_net_margin_bps:
            return True, est_bps_h, expected_net_margin_bps, "INSUFFICIENT_NET_MARGIN"
        return False, est_bps_h, expected_net_margin_bps, "CLEAR"

    def _propose(self, side, target, quantity, level=-1, market=False):
        if side == Side.BUY and self.buy_blocked:
            return None
        return super()._propose(side, target, quantity, level, market)

    def _accept_confirmation(self, record, account, *, defer_decision=False):
        updated = record.snapshot
        order_id = updated.intent.client_order_id
        old = self.orders[order_id]
        delta = updated.cumulative_filled_quantity - old.cumulative_filled_quantity
        if delta > ZERO:
            if updated.intent.side == Side.BUY:
                if self.entry_time_utc is None:
                    self.entry_time_utc = parse_utc(record.observed_at)
                    self.entry_price_dec = updated.intent.limit_price or self.price
                    self.entry_time_unrecoverable = False
            elif account.inventory == ZERO:
                self.entry_time_utc = None
                self.entry_price_dec = None
                self.entry_time_unrecoverable = False
        return super()._accept_confirmation(record, account, defer_decision=defer_decision)

    def _observe(self, event, account):
        # Compute causal observation time strictly BEFORE super()._observe so initial
        # sequence==1 seeding obeys the causal funding gate.
        # Demo source bars timestamp the close; research bars timestamp the open.
        obs_utc = parse_utc(event["time"])
        if 'source_bar' not in event:
            obs_utc += timedelta(hours=1, microseconds=-1)
        blocked, est_bps_h, net_margin_bps, block_reason = self._evaluate_entry_block(obs_utc)
        prev_blocked = self.buy_blocked
        self.buy_blocked = blocked
        self.last_funding_bps_h = est_bps_h
        self.total_observed_hours += 1
        if blocked:
            self.blocked_hours += 1
        if blocked != prev_blocked or (self.sequence == 0 and blocked):
            self.gate_events.append(
                {
                    "time": obs_utc.isoformat(),
                    "action": "BLOCK_BUY" if blocked else "UNBLOCK_BUY",
                    "reason": block_reason,
                    "est_funding_bps_h": round(est_bps_h, 4),
                    "expected_net_margin_bps": round(net_margin_bps, 2),
                }
            )

        super()._observe(event, account)

        if self.use_f11_limit_exit:
            if self.closed_by_breakout and self.reason and self.reason not in self._recorded_exit_reasons:
                self._recorded_exit_reasons.add(self.reason)
                self.exit_reasons.append(self.reason)
            elif (
                self.closed_for_limit_exit
                and not (D(self.prices[0]) <= self.price <= D(self.prices[-1]))
                and "BREAKOUT" not in self._recorded_exit_reasons
            ):
                self._recorded_exit_reasons.add("BREAKOUT")
                self.exit_reasons.append("BREAKOUT")

        if self.state == "RUNNING":
            # Cancel working BUY orders if funding gate is active.
            if self.buy_blocked:
                for order in self.active:
                    if order.intent.side == Side.BUY:
                        self.cancellations.add(order.intent.client_order_id)
            else:
                # Re-arm buy order if previously blocked and currently flat with no active orders.
                if self.account.inventory == ZERO and not self.active and self.pending_rebuild is None:
                    self._seed()

        # Optional causal exit timing gate while holding inventory (active in both RUNNING and PAUSED states,
        # mirroring InventoryRiskGrid so stranded breakout inventory can also exit on high funding bleed).
        p = self.funding_policy
        if (
            self.state in {"RUNNING", "PAUSED"}
            and p.exit_mode != "none"
            and self.account.inventory > ZERO
            and self.entry_time_utc is not None
        ):
            hold_h = max(0.0, (obs_utc - self.entry_time_utc).total_seconds() / 3600.0)
            # Compute causal cumulative funding already paid on this open lot (events strictly <= obs_utc).
            lo = bisect_right(self._all_funding_times, self.entry_time_utc)
            hi = bisect_right(self._all_funding_times, obs_utc, lo)
            paid_bps = sum(
                float(self._all_funding_events[i][2]) * 10_000.0
                for i in range(lo, hi)
            )
            exit_reason = None
            if p.exit_mode == "funding_bleed":
                if p.exit_bps_h is not None and est_bps_h >= p.exit_bps_h and paid_bps > 0:
                    exit_reason = "FUNDING_SPIKE_EXIT"
                elif p.exit_bps_h is not None and est_bps_h >= p.exit_bps_h * 2.0:
                    exit_reason = "FUNDING_EXTREME_EXIT"
                elif p.max_hold_hours is not None and hold_h >= p.max_hold_hours and est_bps_h > 0:
                    exit_reason = "FUNDING_AGE_EXIT"
            elif p.exit_mode == "net_margin":
                gross_bps = self._grid_gross_spread_bps()
                tx_bps = self._roundtrip_tx_bps()
                remaining_margin = gross_bps - tx_bps - paid_bps - max(0.0, est_bps_h) * 24.0
                if remaining_margin <= 0.0:
                    exit_reason = "FUNDING_MARGIN_EXHAUSTED"
                elif p.max_hold_hours is not None and hold_h >= p.max_hold_hours and est_bps_h > 0:
                    exit_reason = "FUNDING_AGE_EXIT"
            if exit_reason is not None:
                if self.use_f11_limit_exit:
                    if exit_reason not in self._recorded_exit_reasons:
                        self._recorded_exit_reasons.add(exit_reason)
                        self.exit_reasons.append(exit_reason)
                        self.funding_exit_triggers += 1
                        self.gate_events.append(
                            {
                                "time": obs_utc.isoformat(),
                                "action": "EXIT_POSITION_F11",
                                "reason": exit_reason,
                                "already_in_limit_exit": bool(self.closed_for_limit_exit),
                                "hold_hours": round(hold_h, 2),
                                "paid_funding_bps": round(paid_bps, 2),
                                "est_funding_bps_h": round(est_bps_h, 4),
                            }
                        )
                    # Route into the single authoritative F11 reduce-only LIMIT exit lifecycle
                    # without duplicating sell orders or overwriting an already-active F11 exit.
                    if not self.closed_for_limit_exit:
                        self._risk(exit_reason, exit_position=False)
                        self._settle()
                else:
                    self.funding_exit_triggers += 1
                    self.gate_events.append(
                        {
                            "time": obs_utc.isoformat(),
                            "action": "EXIT_POSITION",
                            "reason": exit_reason,
                            "hold_hours": round(hold_h, 2),
                            "paid_funding_bps": round(paid_bps, 2),
                            "est_funding_bps_h": round(est_bps_h, 4),
                        }
                    )
                    self._risk(exit_reason, exit_position=True)
                    self._settle()



@dataclass(frozen=True)
class VolatilityPolicy:
    candidate_id: str = "C5"
    vol_window_hours: int = 48
    k_mult: float = 3.0
    horizon_hours: float = 1.0
    min_half_width: float = 0.006
    max_half_width: float = 0.035
    extreme_vol_mult: float | None = 2.0
    allow_flat_rebuild: bool = True
    min_rebuild_interval: int = 24
    rebuild_width_delta: float = 0.25
    reference_vol_1h: float = 0.00445  # Frozen from training window; never refit on OOS!

    def __post_init__(self) -> None:
        if self.vol_window_hours < 2:
            raise ValueError("vol_window_hours must be >= 2")
        if not (0 < self.min_half_width <= self.max_half_width < 0.25):
            raise ValueError("invalid half-width bounds")
        if self.reference_vol_1h <= 0:
            raise ValueError("reference_vol_1h must be positive")



def causal_realized_vol_1h(closes: list[float], window: int, fallback_vol: float) -> float:
    """Hourly log-return standard deviation using only strictly past closes."""
    if len(closes) < 3:
        return fallback_vol
    tail = [float(close) for close in closes[-(window + 1):]]
    if len(tail) < 3 or any(not math.isfinite(close) or close <= 0 for close in tail):
        return fallback_vol
    log_prices = [math.log(close) for close in tail]
    returns = [current - previous for previous, current in zip(log_prices, log_prices[1:])]
    vol = statistics.stdev(returns)
    return vol if math.isfinite(vol) and vol > 1e-8 else fallback_vol



def adaptive_half_width(vol_1h: float, policy: VolatilityPolicy) -> float:
    raw = policy.k_mult * vol_1h * math.sqrt(policy.horizon_hours)
    return float(max(policy.min_half_width, min(policy.max_half_width, raw)))



class VolatilityAdaptiveGrid(GridExecution):
    """GridExecution subclass adapting grid width and entry gating to causal RV."""

    def __init__(
        self,
        *args: Any,
        vol_policy: VolatilityPolicy,
        warmup_closes: list[float],
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.vol_policy = vol_policy
        # Keep only the necessary trailing warmup closes (strictly pre-window).
        keep = max(vol_policy.vol_window_hours + 2, 10)
        self._warmup_closes = tuple(float(x) for x in warmup_closes[-keep:])
        self.close_history: list[float] = list(self._warmup_closes)
        self.current_vol_1h = causal_realized_vol_1h(
            self.close_history, vol_policy.vol_window_hours, vol_policy.reference_vol_1h
        )
        self.current_half_width = adaptive_half_width(self.current_vol_1h, vol_policy)
        self.buy_blocked = False
        self.blocked_hours = 0
        self.total_observed_hours = 0
        self.adaptive_rebuilds = 0
        self.vol_events: list[dict[str, Any]] = []

    _checkpoint_fields = ('close_history', 'current_vol_1h', 'current_half_width',
                          'buy_blocked', 'blocked_hours', 'total_observed_hours',
                          'adaptive_rebuilds', 'vol_events')

    def _subclass_checkpoint(self) -> dict[str, Any]:
        checkpoint = {name: getattr(self, name) for name in self._checkpoint_fields}
        checkpoint['close_history'] = self.close_history.copy()
        checkpoint['vol_events'] = self.vol_events.copy()
        return checkpoint

    def _restore_subclass_checkpoint(self, state, payload, broker, store) -> None:
        checkpoint = payload['subclass_state']
        for name in self._checkpoint_fields:
            value = checkpoint[name]
            setattr(self, name, list(value) if isinstance(value, list) else value)

    def _stage(self) -> VolatilityAdaptiveGrid:
        staged = super()._stage()
        staged.close_history = self.close_history.copy()
        staged.vol_events = self.vol_events.copy()
        return staged

    def deployment(self) -> dict[str, Any]:
        return super().deployment() | {
            "r10_strategy": "C_VOL_ADAPTIVE_GRID",
            "vol_policy": asdict(self.vol_policy),
            "warmup_closes": list(self._warmup_closes),
        }

    def _propose(self, side, target, quantity, level=-1, market=False):
        if side == Side.BUY and self.buy_blocked:
            return None
        return super()._propose(side, target, quantity, level, market)

    def _is_extreme_vol(self, vol_1h: float) -> bool:
        mult = self.vol_policy.extreme_vol_mult
        if mult is None:
            return False
        return vol_1h > mult * self.vol_policy.reference_vol_1h

    def _observe(self, event, account):
        p = self.vol_policy
        # Pre-observation extreme volatility check using strictly available history
        # (including current completed bar close, which only affects orders for future bars).
        price_f = float(event["price"])
        if self.sequence > 0:
            self.close_history.append(price_f)
            if len(self.close_history) > p.vol_window_hours + 8:
                self.close_history = self.close_history[-(p.vol_window_hours + 8) :]
        self.current_vol_1h = causal_realized_vol_1h(
            self.close_history, p.vol_window_hours, p.reference_vol_1h
        )
        new_hw = adaptive_half_width(self.current_vol_1h, p)
        extreme = self._is_extreme_vol(self.current_vol_1h)
        prev_blocked = self.buy_blocked
        self.buy_blocked = extreme
        self.total_observed_hours += 1
        if extreme:
            self.blocked_hours += 1
        if extreme != prev_blocked or (self.sequence == 0 and extreme):
            self.vol_events.append(
                {
                    "sequence": self.sequence + 1,
                    "action": "EXTREME_VOL_BLOCK" if extreme else "VOL_NORMALIZED",
                    "vol_1h": round(self.current_vol_1h, 6),
                    "ref_vol_1h": round(p.reference_vol_1h, 6),
                    "target_half_width": round(new_hw, 5),
                }
            )

        super()._observe(event, account)

        if self.state != "RUNNING":
            return

        if self.buy_blocked:
            for order in self.active:
                if order.intent.side == Side.BUY:
                    self.cancellations.add(order.intent.client_order_id)
            return

        # Re-arm if unblocked and flat with no working orders.
        if self.account.inventory == ZERO and not self.active and self.pending_rebuild is None:
            self._seed()

        # Optional flat-only adaptive width rebuild.
        if (
            p.allow_flat_rebuild
            and self.account.inventory == ZERO
            and self.pending_rebuild is None
            and (self.sequence - self.last_rebuild) >= p.min_rebuild_interval
        ):
            width_rel_change = abs(new_hw - self.current_half_width) / max(1e-9, self.current_half_width)
            center_drift = abs(price_f - float(self.center)) / max(1e-9, float(self.center))
            if width_rel_change >= p.rebuild_width_delta or center_drift >= 0.5 * self.current_half_width:
                self.current_half_width = new_hw
                spacing = 2.0 * new_hw * price_f
                self.adaptive_rebuilds += 1
                self.vol_events.append(
                    {
                        "sequence": self.sequence,
                        "action": "ADAPTIVE_FLAT_REBUILD",
                        "center": round(price_f, 4),
                        "vol_1h": round(self.current_vol_1h, 6),
                        "half_width": round(new_hw, 5),
                    }
                )
                self._rebuild(price_f, spacing)



def validate_hourly_timeline(
    values: Any, *, start: datetime | None = None, end: datetime | None = None,
) -> pd.DatetimeIndex:
    """Reject malformed hours in source order; never sort, deduplicate or fill."""
    import pandas as pd

    stamps = [pd.Timestamp(v) for v in values]
    if not stamps or any(pd.isna(t) or t.tzinfo is None for t in stamps):
        raise ValueError("Complete timezone-aware UTC hourly timeline required")
    times = pd.DatetimeIndex([t.tz_convert("UTC") for t in stamps])
    if times.has_duplicates:
        raise ValueError("Duplicate hourly timestamps")
    if not times.is_monotonic_increasing:
        raise ValueError("Hourly timestamps must be strictly increasing")
    if not times.equals(times.floor("h")):
        raise ValueError("UTC timestamps must align to whole hours")
    expected = pd.date_range(
        start if start is not None else times[0],
        end if end is not None else times[-1] + pd.Timedelta(hours=1),
        freq="h", inclusive="left",
    )
    if not times.equals(expected):
        raise ValueError("Missing hourly bars or incorrect coverage boundary; no filling permitted")
    return times

def synthetic_hourly_funding_events(
    dates: Any, closes: Any, *, constant_hourly_bps: float | None = None,
    regime_switch_bps: tuple[int, float, float] | None = None,
) -> list[tuple[datetime, Decimal, Decimal, str]]:
    """One settlement per observed bar close, shared by signals and accounting."""
    events = []
    for i, (date, close) in enumerate(zip(dates, closes)):
        if constant_hourly_bps is not None:
            bps = constant_hourly_bps
        else:
            assert regime_switch_bps is not None
            switch, pre, post = regime_switch_bps
            bps = pre if i < switch else post
        events.append((
            parse_utc(date) + timedelta(hours=1, microseconds=-1),
            D(str(close)), D(str(bps)) / D(10000), "SyntheticHourly",
        ))
    return events

def make_grid_config(
    anchor_price: float,
    *,
    half_width_pct: float = 0.01,
    max_cash_committed: float = 10.0,
    fee_bps: float = 3.0,
    slippage_bps: float = 2.0,
    order_ttl: int = 100,
    breakout: str = "pause",
) -> GridConfig:
    """Create a GridConfig aligned to the R08 single-level control structure."""
    half_w = max(0.002, min(0.20, float(half_width_pct)))
    lower = round(anchor_price * (1.0 - half_w), 2)
    upper = round(anchor_price * (1.0 + half_w), 2)
    if lower >= anchor_price:
        lower = round(anchor_price - 0.02, 2)
    if upper <= anchor_price:
        upper = round(anchor_price + 0.02, 2)
    return GridConfig(
        mode="arithmetic",
        lower=lower,
        upper=upper,
        levels=1,
        initial_cash=10000.0,
        initial_inventory=0,
        initial_price=round(anchor_price, 2),
        quantity=1,
        max_inventory=1,
        max_cash_committed=float(max_cash_committed),
        atr_window=3,
        atr_multiplier=1.0,
        rebuild_threshold=2.0,
        min_rebuild_interval=3,
        max_turnover=10.0,
        breakout=breakout,
        max_drawdown=0.2,
        minimum_price=0.01,
        minimum_quantity=1,
        fee_bps=float(fee_bps),
        slippage_bps=float(slippage_bps),
        order_ttl=int(order_ttl),
        center_rule="last_close",
        expiry_reseed_limit=0,
        expiry_reseed_interval=100,
    )
