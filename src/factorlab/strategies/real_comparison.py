"""Fixed-parameter retrospective raw-price comparison; never financial admission."""
from dataclasses import asdict

import numpy as np
import pandas as pd

from factorlab.backtest.execution import ExecutionBacktestConfig
from factorlab.backtest.fees import FeeSchedule
from factorlab.backtest.target import run_target_positions
from factorlab.errors import SchemaError
from factorlab.evaluation.research import EvaluationContext, ResearchEvaluation
from factorlab.metrics.risk import drawdown_series
from factorlab.strategies.dual_ma import DualMAConfig, moving_average_signals, prepare_inputs
from factorlab.strategies.technical import (
    BollingerConfig, RSIConfig, MACDConfig, CTAConfig, technical_signals,
)
from factorlab.strategies.technical_research import SAFETY

CONFIG_TYPES = {"dual_ma": DualMAConfig, "bollinger": BollingerConfig,
                "rsi": RSIConfig, "macd": MACDConfig, "cta": CTAConfig}
NAMES = (*CONFIG_TYPES, "buy_hold")
RETURN_BASIS = "RAW_PRICE_RETURN_NET_OF_TRADING_COSTS"
COMPLETED = "RAW_PRICE_COMPARISON_COMPLETED"


def compare(bars, calendar, configuration, *, source_kind="REAL_CANDIDATE"):
    """Use one raw input, execution contract and benchmark for all six mandates."""
    if configuration["signal_price_column"] != "raw_close":
        raise SchemaError("real comparison requires explicit raw_close signals")
    if set(configuration["strategies"]) != set(NAMES):
        raise SchemaError("comparison requires exactly the six fixed mandates")
    if configuration["strategies"]["buy_hold"]:
        raise SchemaError("buy_hold uses the shared mandate without strategy overrides")
    common = configuration["common"]
    configs = {}
    for name, cls in CONFIG_TYPES.items():
        parameters = configuration["strategies"][name]
        if set(common) & set(parameters):
            raise SchemaError("strategy parameters cannot override shared execution/window")
        configs[name] = cls(**common, **parameters)
    warmup = pd.Timestamp(configuration["warmup_start"])
    if warmup >= pd.Timestamp(common["start"]):
        raise SchemaError("warmup_start must precede research start")
    dates = pd.DatetimeIndex(calendar)
    window = (dates >= warmup) & (dates <= pd.Timestamp(common["end"]))
    dates = dates[window]
    # Drop vendor adjustment fields, rather than aliasing raw into adjusted units.
    raw = bars.loc[pd.to_datetime(bars.date).between(warmup, pd.Timestamp(common["end"])),
                   [c for c in bars.columns if not c.startswith("adj_")]].reset_index(drop=True)
    frame, research = prepare_inputs(raw, dates, configs["dual_ma"], signal_price_column="raw_close")
    signals = {}
    for name, config in configs.items():
        generator = moving_average_signals if name == "dual_ma" else technical_signals
        signals[name] = generator(frame, dates, config, signal_price_column="raw_close")
    mandate = frame.loc[frame.date.isin(research), ["date", "symbol"]].reset_index(drop=True)
    mandate["signal"] = "hold"
    mandate["target_weight"] = np.nan
    mandate.loc[0, ["signal", "target_weight"]] = ["predeclared_first_open", common["max_weight"]]
    signals["buy_hold"] = mandate
    result = execute_signals(signals, frame, research, configuration, source_kind=source_kind)
    result.update(calendar=dates, parameters={name: asdict(config) for name, config in configs.items()})
    return result


def execute_signals(signals, frame, research, configuration, *, source_kind):
    """Evaluate supplied entry/exit targets through the shared execution contract."""
    common = configuration["common"]
    fees = FeeSchedule.a_share_default(**configuration["fees"])
    execution = ExecutionBacktestConfig(initial_cash=common["initial_cash"], board_lot=common["board_lot"])
    legs = {name: run_target_positions(signals[name], frame, research, execution, fees,
                                      buy_at_first_open=name == "buy_hold") for name in NAMES}
    context = EvaluationContext(dataset_id=configuration["manifest_sha256"],
        universe_id=common["symbol"], label="raw_price_return", label_id="raw_close_no_distributions",
        benchmark_id="buy_hold_same_execution", calendar=tuple(research.strftime("%Y-%m-%d")),
        holding_days=1, source_kind=source_kind)
    evaluator = ResearchEvaluation(context)
    evaluations, summary = {}, {}
    benchmark = legs["buy_hold"]["nav"]
    for name, leg in legs.items():
        nav, trades = leg["nav"], leg["trades"]
        nav["benchmark_nav"] = benchmark.strategy_nav.to_numpy()
        nav["benchmark_return"] = benchmark.strategy_return.to_numpy()
        nav["transaction_cost"] = nav.date.map(trades.groupby("execution_date").transaction_cost.sum()).fillna(0.0)
        notional = trades.groupby("execution_date").trade_notional.sum()
        nav["turnover"] = nav.date.map(notional).fillna(0.0) / nav.portfolio_value.shift(1, fill_value=common["initial_cash"])
        nav["holdings"] = nav.shares.gt(0).astype(int)
        nav["drawdown"] = drawdown_series(nav.strategy_nav)
        evaluation = evaluator.portfolio(name, nav, trades=trades, benchmark_only=name == "buy_hold")
        evaluations[name] = evaluation
        stats = {key: metric.value for key, metric in evaluation.metrics.items()}
        stats.update(status="SUCCEEDED", return_basis=RETURN_BASIS,
            total_return_status="TOTAL_RETURN_UNAVAILABLE", total_return=None,
            rejection_count=len(leg["rejections"]),
            rejection_reasons={str(k): int(v) for k, v in leg["rejections"].reason.value_counts().items()},
            holding_time_ratio=float(nav.holdings.mean()),
            fees_excluding_slippage=float(trades.transaction_cost.sum() - trades.slippage.sum()),
            slippage=float(trades.slippage.sum()), final_equity=float(nav.portfolio_value.iloc[-1]),
            relative_buy_hold_return=float(nav.strategy_nav.iloc[-1] / benchmark.strategy_nav.iloc[-1] - 1.0),
            terminal_pending_target=None if pd.isna(nav.pending_target.iloc[-1]) else float(nav.pending_target.iloc[-1]),
            terminal_close_target=None if pd.isna(signals[name].target_weight.iloc[-1]) else float(signals[name].target_weight.iloc[-1]))
        summary[name] = stats
    return dict(signals=signals, legs=legs, evaluations=evaluations, summary=summary,
                input_bars=frame, research=research, fees=fees,
                status=COMPLETED, safety=SAFETY)






