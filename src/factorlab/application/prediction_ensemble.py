"""Frozen ensemble scores to existing Top-K and cash-account execution machinery."""
from dataclasses import dataclass

import numpy as np
import pandas as pd

from factorlab.cross_market.adapters import USEquityAdapter
from factorlab.cross_market.engine import ExecutionEngine
from factorlab.errors import SchemaError
from factorlab.portfolio.topk import select_top_k


TIE_ORDERS = ("canonical", "reverse")


def construct_ensemble_targets(scores, trading_dates, *, top_k=20,
                               rebalance_every=5, minimum_cross_section=1,
                               tie_order="canonical"):
    """Use a fixed calendar anchor; missing scheduled observations are errors.

    Reverse symbol order is a predeclared sensitivity, not a return-selected rule.
    Symbols are reversibly relabeled only while invoking the existing selector.
    """
    if tie_order not in TIE_ORDERS:
        raise ValueError("tie_order must be canonical or reverse")
    calendar = pd.DatetimeIndex(pd.to_datetime(list(trading_dates))).normalize()
    if calendar.empty or calendar.has_duplicates or not calendar.is_monotonic_increasing:
        raise ValueError("nonempty unique increasing trading_dates required")
    frame = scores.copy()
    frame["date"] = pd.to_datetime(frame.date).dt.normalize()
    if not frame.date.isin(calendar).all():
        raise SchemaError("scores outside declared signal calendar")
    if "status" in frame:
        frame.loc[~frame.status.eq("AVAILABLE"), "score"] = np.nan
    # Calendar rows retain absent scheduled dates in select_top_k's schedule.
    # An absent row receives no finite score and can never become a holding.
    absent = calendar.difference(frame.date.unique())
    placeholder = "__missing_scheduled_signal__"
    if placeholder in set(frame.symbol):
        raise SchemaError("reserved missing-signal symbol")
    frame = pd.concat([frame, pd.DataFrame({"date": absent, "symbol": placeholder,
                                           "score": np.nan})], ignore_index=True)
    symbols = sorted(frame.symbol.astype(str).unique())
    mapping = dict(zip(symbols, reversed(symbols))) if tie_order == "reverse" else {}
    if mapping:
        frame["symbol"] = frame.symbol.map(mapping)
    selected = select_top_k(frame, top_k=top_k, rebalance_every=rebalance_every,
                            trading_dates=calendar,
                            minimum_cross_section=minimum_cross_section)
    if mapping:
        selected["symbol"] = selected.symbol.map(mapping)
    return selected


@dataclass(frozen=True)
class EnsembleExecutionResult:
    targets: pd.DataFrame
    execution: object
    daily: pd.DataFrame
    evaluation: object
    tie_order: str


def execute_ensemble(scores, *, adapter, bars, signal_dates, start, end,
                     benchmark, evaluator, name="ensemble", initial_cash=1_000_000,
                     top_k=20, rebalance_every=5, minimum_cross_section=1,
                     tie_order="canonical"):
    """Execute close-known scores at next session raw open, evaluate full NAV.

    This low-level score adapter is non-admission research plumbing. Receipt
    qualification and historical-replay authorization belong to the caller;
    invoking it does not authorize any prediction for a trading decision.

    ``benchmark`` supplies date, benchmark_nav and benchmark_return, normalized
    from the same origin as the account. Adapter owns identity, raw-price,
    action evidence, cash settlement and dated fee contracts.
    """
    if not isinstance(adapter, USEquityAdapter):
        raise TypeError("ensemble account execution requires USEquityAdapter")
    if hasattr(scores, "predictions"):
        scores = scores.predictions
    targets = construct_ensemble_targets(scores, signal_dates, top_k=top_k,
        rebalance_every=rebalance_every, minimum_cross_section=minimum_cross_section,
        tie_order=tie_order)
    execution = ExecutionEngine(adapter, initial_cash).run(bars,
        targets.rename(columns={"symbol": "instrument_id"}), start, end)
    daily = execution.nav.rename(columns={"nav": "strategy_nav"}).copy()
    daily["strategy_return"] = daily.strategy_nav.div(
        daily.strategy_nav.shift(fill_value=1.0)).sub(1)
    daily = daily.merge(benchmark[["date", "benchmark_nav", "benchmark_return"]],
                        on="date", how="left", validate="one_to_one")
    trades = execution.trades.copy()
    if trades.empty:
        trades = pd.DataFrame(columns=["execution_date", "trade_notional", "transaction_cost"])
    else:
        trades["execution_date"] = trades.date
        trades["trade_notional"] = trades.quantity * trades.price
        trades["transaction_cost"] = trades.fee
    costs = trades.groupby("execution_date").transaction_cost.sum()
    notionals = trades.groupby("execution_date").trade_notional.sum()
    daily["transaction_cost"] = daily.date.map(costs).fillna(0.0)
    opening_equity = daily.strategy_nav.shift(fill_value=1.0) * initial_cash
    daily["turnover"] = daily.date.map(notionals).fillna(0.0) / opening_equity
    positions = execution.positions
    market_value = positions.groupby("date").market_value.sum() if not positions.empty else pd.Series(dtype=float)
    daily["market_value"] = daily.date.map(market_value).fillna(0.0)
    holdings = positions.groupby("date").size() if not positions.empty else pd.Series(dtype=int)
    daily["holdings"] = daily.date.map(holdings).fillna(0).astype(int)
    evaluation = evaluator.portfolio(name, daily, trades=trades, positions=positions)
    return EnsembleExecutionResult(targets, execution, daily, evaluation, tie_order)
