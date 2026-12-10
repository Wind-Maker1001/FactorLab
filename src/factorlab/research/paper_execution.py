"""Budgeted Paper execution assumptions, guardrails and bounded LIMIT exits."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from typing import Any

from factorlab.integrations.binance_futures_trading.rules import common_step
from factorlab.strategies.grid_execution import GridExecution, GridRules
from factorlab.trading.contracts import OrderEvent, OrderIntent, ZERO
from factorlab.trading.paper import PaperBroker, Quote

D = Decimal
USDT_QUANTUM = D("0.00000001")
DEFAULT_PAPER_FEE_RATE = D("0.0003")
DEFAULT_PAPER_SLIPPAGE = D("0.0002")
MODEL_BASELINE = "NO_F11_NO_F08_STRANDED_POSITION_BASELINE"
MODEL_F11_ONLY = "F11_EXIT_ONLY_NO_ROTATION"
MODEL_F11_F08 = "F11_F08_FULL_LIFECYCLE"


@dataclass(frozen=True)
class DemoGuardrails:
    """Explicit Binance USD-M Demo contract & continuous-authorization guardrails."""

    min_notional: Decimal = D("5")
    max_notional: Decimal = D("7")
    max_quantity: Decimal = D("0.04")
    max_open_orders: int = 1
    percent_price_down: Decimal = D("0.97")
    percent_price_up: Decimal = D("1.03")
    exit_reprice_seconds: int = 180
    exit_max_attempts: int = 5
    total_orders: int = 100
    total_notional: Decimal = D("700")
    window_orders: int = 4
    window_seconds: int = 10800
    max_loss: Decimal | None = D("1")
    enable_f11: bool = True
    enable_f08: bool = True
    enforce_min_notional_on_exit: bool = True
    enforce_max_notional_on_exit: bool = True
    enforce_percent_price: bool = True

    @property
    def model_label(self) -> str:
        if not self.enable_f11 and not self.enable_f08:
            return MODEL_BASELINE
        if self.enable_f11 and not self.enable_f08:
            return MODEL_F11_ONLY
        return MODEL_F11_F08

class _CampaignPaperBroker(PaperBroker):
    """Keep simulated POST consumption in the account snapshot across Grid generations."""

    def __init__(self, *args, guardrails: DemoGuardrails, **kwargs):
        super().__init__(*args, **kwargs)
        self.guardrails = guardrails

    @property
    def campaign(self) -> dict[str, Any]:
        return self.state.runtime["offline_campaign"]

    def set_quote(self, quote: Quote) -> None:
        super().set_quote(quote)
        campaign = self.state.runtime.get("offline_campaign")
        if campaign is None:
            campaign = {"expires_at": quote.observed_at, "window_posts": 0, "posts": 0, "notional": ZERO}
            self.state.runtime["offline_campaign"] = campaign
        if quote.observed_at >= campaign["expires_at"]:
            campaign["expires_at"] = quote.observed_at + timedelta(seconds=self.guardrails.window_seconds)
            campaign["window_posts"] = 0

    def global_post_blocked(self, notional: Decimal) -> bool:
        return (
            self.campaign["posts"] >= self.guardrails.total_orders
            or self.campaign["notional"] + notional > self.guardrails.total_notional
        )

    def window_post_blocked(self) -> bool:
        return self.campaign["window_posts"] >= self.guardrails.window_orders

    def submit_order(self, intent: OrderIntent) -> OrderEvent:
        # Controller admission has passed. Persist consumption in the same
        # transaction as the dispatch and its receipt, whatever the order status.
        campaign = self.campaign
        campaign["window_posts"] += 1
        campaign["posts"] += 1
        ref_px = intent.limit_price
        if ref_px is None:
            quote = self.state.quotes.get(intent.instrument_id)
            ref_px = quote.price if quote is not None else ZERO
        campaign["notional"] += intent.quantity * ref_px
        return super().submit_order(intent)

@dataclass(frozen=True)
class ExecutionAssumptions:
    """Explicit conditional execution assumptions for offline bar/close replay.

    Hourly OHLC closes and synthetic close-only paths are NOT real executable
    exchange orderbooks. Every offline simulation explicitly declares its
    fill/liquidity/delay/fault assumption profile here.
    """

    profile_name: str
    assumption_summary: str
    evidence_label: str = "CONDITIONAL_EXECUTION_ASSUMPTION"
    fee_rate: Decimal = DEFAULT_PAPER_FEE_RATE
    slippage: Decimal = DEFAULT_PAPER_SLIPPAGE
    half_spread_bps: Decimal = D("0")
    capacity_per_bar: Decimal | None = D("0.10")
    use_bar_volume: bool = False
    participation: Decimal = D("1")
    exit_marketable_at_submit: bool = True
    exit_fill_delay_bars: int = 0
    exit_cannot_fill: bool = False
    gap_band_check: bool = False
    inject_cancel_unknown_once: bool = False
    inject_cancel_already_consumed_after: int | None = None
    inject_cancel_fill_race_once: bool = False

def execution_profile(name: str, *, use_bar_volume: bool = False) -> ExecutionAssumptions:
    """Return one of the predeclared R09 conditional execution assumption profiles."""
    if name == "IDEAL_LIMIT_FILL":
        return ExecutionAssumptions(
            profile_name="IDEAL_LIMIT_FILL",
            assumption_summary=(
                "Conditional assumption: marketable F11 reduce-only SELL LIMIT at the tick-rounded "
                "adverse bid fills immediately within bar capacity (0.10 NVDA/bar or bar volume), "
                "with 3 bps fee and 2 bps slippage; all real exchange filters & Demo guardrails enforced."
            ),
            fee_rate=DEFAULT_PAPER_FEE_RATE,
            slippage=DEFAULT_PAPER_SLIPPAGE,
            half_spread_bps=D("0"),
            capacity_per_bar=None if use_bar_volume else D("0.10"),
            use_bar_volume=use_bar_volume,
            exit_marketable_at_submit=True,
            exit_fill_delay_bars=0,
        )
    if name == "LIMITED_CAPACITY_PARTIAL":
        return ExecutionAssumptions(
            profile_name="LIMITED_CAPACITY_PARTIAL",
            assumption_summary=(
                "Conditional assumption: executable liquidity capped at 0.02 NVDA/bar (50% of 0.04 lot), "
                "same entry price basis as baseline (3 bps fee, 2 bps slippage), forcing multi-bar partial "
                "fills and exercising F11 anti-dust / MIN_NOTIONAL protection on <5 USDT remainders."
            ),
            fee_rate=DEFAULT_PAPER_FEE_RATE,
            slippage=DEFAULT_PAPER_SLIPPAGE,
            half_spread_bps=D("0"),
            capacity_per_bar=D("0.02"),
            use_bar_volume=False,
            exit_marketable_at_submit=True,
            exit_fill_delay_bars=0,
        )
    if name == "DELAYED_EXIT_FILL":
        return ExecutionAssumptions(
            profile_name="DELAYED_EXIT_FILL",
            assumption_summary=(
                "Conditional assumption: same entry basis as baseline, but passive F11 reduce-only SELL LIMIT "
                "rests in queue for >=2 bars (2h on 1h bars) before filling at its limit when the adverse bid "
                "reaches it; reprices downward "
                "after cooldown if price drops (up to EXIT_MAX_ATTEMPTS=5)."
            ),
            fee_rate=DEFAULT_PAPER_FEE_RATE,
            slippage=DEFAULT_PAPER_SLIPPAGE,
            half_spread_bps=D("0"),
            capacity_per_bar=None if use_bar_volume else D("0.10"),
            use_bar_volume=use_bar_volume,
            exit_marketable_at_submit=False,
            exit_fill_delay_bars=2,
        )
    if name == "UNFILLED_EXIT_TIMEOUT":
        return ExecutionAssumptions(
            profile_name="UNFILLED_EXIT_TIMEOUT",
            assumption_summary=(
                "Conditional assumption: same entry basis as baseline, severe liquidity drought where F11 "
                "reduce-only SELL LIMIT orders cannot fill; exercises bounded repricing up to "
                "EXIT_MAX_ATTEMPTS=5 then EXIT_RETRY_LIMIT_EXCEEDED."
            ),
            fee_rate=DEFAULT_PAPER_FEE_RATE,
            slippage=DEFAULT_PAPER_SLIPPAGE,
            half_spread_bps=D("0"),
            capacity_per_bar=None if use_bar_volume else D("0.10"),
            use_bar_volume=use_bar_volume,
            exit_marketable_at_submit=False,
            exit_fill_delay_bars=999999,
            exit_cannot_fill=True,
        )
    if name == "GAP_AND_CANCEL_FAULT":
        return ExecutionAssumptions(
            profile_name="GAP_AND_CANCEL_FAULT",
            assumption_summary=(
                "Conditional assumption: widened 10 bps half-spread, PERCENT_PRICE [0.97, 1.03] gap block "
                "when bar jump exceeds 3%, 1-bar passive exit wait, plus injected cancel UNKNOWN->RECONCILE fault."
            ),
            fee_rate=DEFAULT_PAPER_FEE_RATE,
            slippage=DEFAULT_PAPER_SLIPPAGE,
            half_spread_bps=D("10"),
            capacity_per_bar=None if use_bar_volume else D("0.10"),
            use_bar_volume=use_bar_volume,
            exit_marketable_at_submit=False,
            exit_fill_delay_bars=1,
            gap_band_check=True,
            inject_cancel_unknown_once=True,
        )
    raise ValueError(f"Unknown execution profile: {name}")

def _floor_step(value: Decimal, step: Decimal) -> Decimal:
    return (value / step).to_integral_value(rounding=ROUND_FLOOR) * step

def _ceil_step(value: Decimal, step: Decimal) -> Decimal:
    return (value / step).to_integral_value(rounding=ROUND_CEILING) * step

def _synthetic_book(
    close: Decimal,
    prev_close: Decimal | None,
    rules: GridRules,
    assumptions: ExecutionAssumptions,
) -> dict[str, Decimal]:
    """Derive synthetic top-of-book and mark price from bar close under explicit assumptions."""
    tick = rules.tick_size
    half_spread = assumptions.half_spread_bps / D("10000")
    bid_raw = close * (D("1") - half_spread)
    ask_raw = close * (D("1") + half_spread)
    bid = max(tick, _floor_step(bid_raw, tick))
    ask = max(bid, _ceil_step(ask_raw, tick))
    # Under gap_band_check, when a single bar jumps >3% relative to prev_close,
    # model transient mark-vs-bid lag (mark lagging halfway toward prev_close)
    # so PERCENT_PRICE [0.97, 1.03] protection can realistically trigger.
    mark = close
    if assumptions.gap_band_check and prev_close is not None and prev_close > ZERO:
        jump = abs(close - prev_close) / prev_close
        if jump > D("0.03"):
            mark = prev_close
    return {"bid": bid, "ask": ask, "mark": mark}

def _check_percent_price(
    price: Decimal,
    ask: Decimal,
    mark: Decimal,
    guardrails: DemoGuardrails,
) -> str | None:
    if not guardrails.enforce_percent_price:
        return None
    low = mark * guardrails.percent_price_down
    high = mark * guardrails.percent_price_up
    if not (low <= price <= high) or not (low <= ask <= high):
        return "EXIT_PRICE_BAND"
    return None

def _plan_offline_limit_exit(
    *,
    grid: GridExecution,
    inventory: Decimal,
    book: dict[str, Decimal],
    limit_bid: Decimal,
    quote_price_state: Decimal,
    guardrails: DemoGuardrails,
    dispatched_exit_attempts: int,
    halted: bool,
    opening_equity: Decimal,
    current_equity: Decimal,
    broker: _CampaignPaperBroker,
) -> tuple[Decimal | None, Decimal | None, str | None]:
    """Mirror ``DemoGridBridge._plan_limit_exit`` faithfully in offline Paper mode."""
    if halted:
        return None, None, "HALTED"
    tick = common_step(grid.rules.tick_size, grid.rules.tick_size)
    price = _floor_step(limit_bid, tick)
    if price <= ZERO or price < D(str(grid.config.minimum_price)):
        return None, None, "EXIT_PRICE_FILTER"

    step = common_step(grid.rules.step_size, grid.rules.step_size)
    min_qty = grid.rules.min_quantity
    max_qty = guardrails.max_quantity
    min_notional = guardrails.min_notional if guardrails.enforce_min_notional_on_exit else ZERO
    available_qty = _floor_step(inventory, step)
    if available_qty <= ZERO or available_qty < min_qty:
        return None, None, "EXIT_MIN_QUANTITY"
    if available_qty * price < min_notional:
        return None, None, "EXIT_MIN_NOTIONAL"

    quote_price = max(price, book["ask"], quote_price_state)
    if guardrails.enforce_max_notional_on_exit:
        max_by_notional = _floor_step(guardrails.max_notional / quote_price, step)
        cap = min(max_qty, max_by_notional)
    else:
        max_by_notional = max_qty
        cap = max_qty

    if available_qty <= cap:
        quantity = available_qty
    else:
        minimum = _ceil_step(max(min_qty, (min_notional / price) if min_notional > ZERO else min_qty), step)
        if cap < minimum:
            return None, None, "EXIT_MAX_NOTIONAL" if max_by_notional < minimum else "EXIT_MAX_QUANTITY"
        chunks = (available_qty / cap).to_integral_value(rounding=ROUND_CEILING)
        quantity = _floor_step(min(cap, available_qty - (chunks - 1) * minimum), step)
        if quantity < minimum:
            return None, None, "EXIT_MAX_NOTIONAL"

    if quantity <= ZERO or quantity > inventory or quantity < min_qty or quantity > max_qty:
        return None, None, "EXIT_MIN_QUANTITY"
    if quantity * price < min_notional:
        return None, None, "EXIT_MIN_NOTIONAL"
    if guardrails.enforce_max_notional_on_exit and quantity * quote_price > guardrails.max_notional:
        return None, None, "EXIT_MAX_NOTIONAL"

    band_err = _check_percent_price(price, book["ask"], book["mark"], guardrails)
    if band_err is not None:
        return None, None, band_err

    if dispatched_exit_attempts >= guardrails.exit_max_attempts:
        return None, None, "EXIT_RETRY_LIMIT_EXCEEDED"

    if guardrails.max_loss is not None and (opening_equity - current_equity) >= guardrails.max_loss:
        return None, None, "EXIT_LOSS_BUDGET_EXHAUSTED"

    if broker.global_post_blocked(quantity * price):
        return None, None, "EXIT_GLOBAL_BUDGET_EXHAUSTED"
    if broker.window_post_blocked():
        return None, None, "EXIT_WINDOW_BUDGET_EXHAUSTED"

    return price, quantity, None
