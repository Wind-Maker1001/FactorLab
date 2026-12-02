"""Offline monthly Ridge model trainer & V2 StrategyPackage builder for native V179/V182.

Enforces the FactorLab cloud boundary and original monthly causal training timing:
- Model training runs strictly offline in research environments (uses scikit-learn lazily).
- Preserves the exact 5-trading-day forward label (LABEL_MATURITY_SESSIONS=5), 508-session
  lookback window, and Ridge(alpha=80.0).
- Monthly training MUST run AFTER the first trading session of month M completes close and
  all 8 equities + ^SP500TR benchmark close bars are available (so the 5-trading-day label
  for train_cutoff = calendar[i - 5] has matured at d_0 = calendar[i]), and BEFORE the first
  natural-week open rebalance that uses a month-M signal (which always occurs strictly after d_0).
- Produces a lightweight, SHA-256 content-addressed JSON model artifact (~170 KB) with
  strict per-month causal metadata (train_start <= train_cutoff < label_maturity_date ==
  effective_from_signal_date).
- Optionally builds content-addressed V2 StrategyPackage archives (default migration='artifact_refresh')
  that embed the frozen artifact as a pure-Python data module for position-preserving monthly refreshes.

Example usage:
  python tools/research/train_v179_v182_ridge.py \
    --market-dir tests/fixtures/v179_v182_original/fixtures/target \
    --benchmark tests/fixtures/v179_v182_original/fixtures/target/benchmark.parquet \
    --output examples/v179_v182_alpaca/artifacts/v179_v182_ridge_target.json
"""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / 'src') not in sys.path:
    sys.path.insert(0, str(ROOT / 'src'))

from factorlab.experiments.ridge_workloads import load_frozen_market, main


if __name__ == '__main__':
    raise SystemExit(main())
