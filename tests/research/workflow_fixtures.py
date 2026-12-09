"""Local synthetic inputs for exercising both existing research engines."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.data.research_input import prepare
from factorlab.dataset.identity import file_hash

ROOT = Path(__file__).resolve().parents[2]


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return path


def comparison_configuration():
    return dict(
        source='CSMAR_PREPARED', manifest_sha256='0' * 64,
        warmup_start='2017-01-01', signal_price_column='raw_close',
        common=dict(symbol='601857.SH', start='2018-01-01', end='2018-12-31',
                    initial_cash=100000.0, max_weight=1.0, board_lot=100,
                    allow_short=False, signal_frequency='daily', execution_timing='next_open'),
        strategies=dict(
            dual_ma=dict(short_window=5, long_window=20),
            bollinger=dict(window=20, deviations=2.0, mode='mean_reversion'),
            rsi=dict(window=14, oversold=30.0, overbought=70.0, exit_rule='overbought'),
            macd=dict(fast=12, slow=26, signal_window=9, zero_filter=False),
            cta=dict(entry_window=20, exit_window=10, atr_window=14, trend_window=50,
                     atr_multiple=3.0, risk_fraction=0.01),
            buy_hold={}),
        fees=dict(commission_bps=3.0, minimum_commission_cny=5.0,
                  slippage_bps=5.0, transfer_fee_bps=0.0))


def research_inputs(root):
    source, raw, research = (root / name for name in ("source", "raw", "research"))
    source.mkdir(parents=True)
    raw.mkdir()
    dates = pd.bdate_range("2017-09-01", "2018-04-30")
    close = 12 + np.sin(np.arange(len(dates)) / 5) - np.arange(len(dates)) / 150
    frame = pd.DataFrame(dict(date=dates, symbol="601857.SH", raw_open=close + .01,
        raw_close=close, raw_high=close + .1, raw_low=close - .1,
        volume=1000000, trade_status=1, is_st=0, adj_close=close))
    frame = pd.concat([frame, frame.assign(symbol='601398.SH')], ignore_index=True)
    frame.to_parquet(source / "bars.parquet", index=False)
    write_json(source / "manifest.json", dict(schema="P5_R03_CSMAR_PRIVATE_V1",
        bars_sha256=file_hash(source / "bars.parquet"), references=[]))
    prepare_config = write_json(root / "prepare.json", dict(
        source_manifest_sha256=file_hash(source / "manifest.json"),
        symbols=["601857.SH", "601398.SH"], start="2017-09-01", end="2018-04-30"))
    prepare(prepare_config, source, raw, research)
    strategy = root / "strategy.py"
    strategy.write_text((ROOT / "examples/custom_strategy/ma_strategy.py").read_text(encoding="utf-8"), encoding="utf-8")
    return dict(source=source, research=research, strategy=strategy,
        source_hash=file_hash(source / "manifest.json"), manifest_hash=file_hash(research / "manifest.json"))
