# P21-03: execution costs and conditional capacity

## Evidence and interpretation

The baseline is `1132935b` (P17-06). This study consumes saved evidence; it does not create trades or alter execution, account authorization, funds or deployments. [Definitions](DEFINITIONS.md) specify signs, units, benchmark causality, history completeness, counterfactual horizons and UNKNOWN encoding. Amounts below are USDT unless explicitly USD.

### Binance Demo: official paper evidence

The saved portfolio journal contains 31 orders. Frozen decision outbox inputs identify a historical decision reference for 17 orders with identifiable cumulative execution notional. Their signed price-cost subtotal is **−0.6422700**: improvement relative to those references, not profit or a full-account cost estimate. Fees across the 31 orders total **0.03499933**. Missing benchmark orders are excluded from the price subtotal, not assigned zero.

The controller has 28 orders; all 28 match portfolio cumulative filled quantity and fee. The remaining three portfolio orders are outside that controller order cut. The acquisition is the existing `old-formal-restore` backup associated with the 2026-12-04 transfer-switch accounting receipt; decision/fill times remain on individual rows. Output account identity is pseudonymized, while order IDs and frozen input identities retain evidence linkage.

Confirmation prefixes are not declared complete. Authoritative cumulative notionals identify aggregate VWAP where available, but do not identify missing fill prices, maker/taker classifications or the absence of intermediate partial fills. Verifiable exchange-arrival quotes and local submission/acknowledgment timestamps are absent; those decomposition and latency fields stay UNKNOWN. The closed bar retained by the decision is a decision reference, not an exchange arrival quote.

There are separately **49 account funding receipts totaling −0.11243854**. Their window extends beyond the selected order cohort, so they are not allocated to these orders or added to execution cost. The analysis reconciles quantity/fee between journals; it does not manufacture a new full-account NAV audit from incomplete execution history.

Machine-readable results: [orders](empirical/binance-demo/orders.jsonl), [groups](empirical/binance-demo/groups.jsonl), [reconciliation](empirical/reconciliation.json).

### Alpaca Paper: official observation, no loaded order sample

The saved official observation is dated 2026-12-05 12:35:59 UTC: USD cash **95,611.24**, equity **99,850.31**, buying power **195,461.55**, and zero open orders at that observation. It provides no saved order confirmations or historical decision/arrival benchmarks. Loaded order evidence is therefore zero, actual historical order count is UNKNOWN, and execution statistics are UNKNOWN rather than inferred from the absence of open orders.

The prior financing audit records two unallocated USD charges on 2026-11-30: REG −0.01 and CAT −0.01. Neither has an order/fill identity; neither is allocated to a strategy or relabeled as an execution fee. CAT is a regulatory trade charge; REG subtype remains unidentified. The existing source references and observation are retained in [alpaca-paper.json](empirical/alpaca-paper.json). Synthetic coexistence fixtures are not official-paper samples.

### Funding Carry: historical replay

The registered `validation--basis--funding_only` capture spans 2024-11-08 through 2025-05-01, with 58 spot/perpetual instrument streams and 4,176 hourly bars. Its **618 admitted wallet fills** produce fees **159.89981677750** and modeled execution-reference price friction **112.1128526000000**. These reconcile with the original capture to **0** and **1.5×10⁻¹³**, respectively, within the existing 10⁻⁶ tolerance. The capture's 143 rejected/unsubmitted sizing attempts are separate from admitted wallet-order fill rates.

The existing independent cash/collateral/FIFO audit passes, including zero residuals for cash, available funds, entry collateral, fees, funding and FIFO NAV. Baseline funding is **+119.87116153304103**; terminal NAV is **9,362.983053555541** from initial capital 10,000. The TCA adapter reuses this audit and explains embedded costs; it does not debit those costs again. Replay `reference_price` is an execution reference, not an independently saved decision benchmark. See [orders](empirical/funding-carry/orders.jsonl), [groups](empirical/funding-carry/groups.jsonl) and the embedded original audit in [reconciliation](empirical/reconciliation.json).

## Capital and impact scenarios

Capital is replayed through the existing wallet engine, preserving the original 50% spot allocation, reserve, lot/minimum-notional, fee, slippage and participation rules. Targets remain the registered schedule. Each variant then receives a fixed-fill incremental cash-friction overlay `Y*sigma*sqrt(Q/V)` with Y = 0, 0.5, 1. Sigma is a one-hour return standard deviation and V a mean one-hour base volume, estimated using lagged 168-hour windows with minimum 24 observations. Both are pre-fill historical proxies. Bucket participation aggregates same-instrument/same-time fill demand before the nonlinear calculation.

| Initial capital | Replay accepted-attempt rate | Rejected attempts | Baseline terminal NAV | Added impact, Y=0.5 | Net return, Y=0.5 | Added impact, Y=1 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 10,000 | 81.21% | 143 | 9,362.9831 | 25.1866 | −6.6220% | 50.3733 |
| 100,000 | 86.19% | 112 | 91,026.4361 | 610.0463 | −9.5836% | 1,220.0926 |
| 1,000,000 | 93.91% | 60 | 901,591.8340 | 6,612.9109 | −10.5021% | 13,225.8219 |

`replay_fill_rate` here is accepted trade attempts divided by accepted plus rejected attempts, not the admitted-order quantity fill rate in the TCA groups. Larger capital clears more minimum-size constraints, which can improve this rate without improving returns. Maximum fill participation against the lagged volume proxy rises from 0.2863% to 1.2323% to 4.6758%; this denominator differs from the replay engine's original participation denominator. The machine output retains both. `maximum_daily_gross_to_nav` is maximum daily-close marked gross exposure divided by NAV, not intraday peak exposure or occupied capital. Unsubmitted target quantities remain separated by instrument and include wholly rejected requests retained in the full replay audit.

All Y values are **scenario assumptions**, not calibrated estimates. Historical bar volume is not executable depth, and Demo matching does not measure endogenous real-market impact. The overlay holds inventory, fills and funding fixed; its terminal NAV is a reproducible cash-flow counterfactual, not a replay of impact-triggered margin/default changes. No finite deployable capacity estimate is identified (`replay_capacity_usdt=null`). [All nine scenarios](capacity/capacity.jsonl) retain the zero-Y unchanged baseline and embedded fees/slippage separately.

## Independent upstream comparison

An isolated environment uses official upstream **NautilusTrader 1.221.0**, not the Talyx custom wheel. [Environment freeze](nautilus-environment.txt) and [results](nautilus.json) record the run. NautilusTrader is LGPL-3.0-only; its license is not replaced by a surrounding project's license. It remains research-only, outside FactorLab's production dependencies.

Three synthetic spot cases align signal visibility, minute timestamps, immediate market activation, bid/ask fills, 0.1% taker fees, initial cash 10,000 and zero BTC: flat round trip, spread round trip and a non-crossing limit canceled on the following minute. Both engines consume the common quotes. Compared signal timestamps, fill quantity/price/time, cash, inventory, fees, NAV and terminal states have no differences. Flat and spread round trips end at NAV 9,999.8 and 9,997.8; the canceled limit has no fill. Funding is NOT_APPLICABLE_SPOT. Failure records are retained; these cases do not exercise rejection or perpetual funding semantics. Neither engine is designated the oracle.

The integration had to respect FactorLab's existing transaction semantics: quote changes go through the controller, and market submission is followed by an explicit fill. These are adapter alignment choices, not execution-engine modifications. Talyx's separation of embedded price friction, fees and carrying charges informed the attribution boundary; no custom implementation or wheel was ported.

## Validation and resource behavior

Independent review identified missing fill-detail export, incomplete-history cumulative-notional retention, rejected-demand shortfall coverage and a mislabeled daily exposure statistic. The implementation now exports bounded event-linked `fills.jsonl`, extends authoritative notional prefixes across subsequent fills and status-only confirmations, includes audited wholly rejected quantities, and names daily-close gross/NAV explicitly. Regression coverage exercises the notional-prefix and fill-export cases.

The final empirical run and related TCA, capacity, stress-adapter/evaluation, paper-control/storage and portfolio-execution/accounting suite passed **198 tests**. Coverage includes signed buy/sell costs, partial increments, duplicate/conflicting confirmations, missing-prefix recovery, canceled/rejected counterfactuals, zero/negative costs, read-only legacy/incremental snapshots, row budgets, units and no repeated NAV deductions.

Synthetic reporting measurements use OS lifetime peak memory, not resident execution telemetry:

| Orders | Time | Peak process memory | Output size |
| ---: | ---: | ---: | ---: |
| 10,000 | 1.592 s | 30,081,024 bytes | 24,877,097 bytes |
| 100,000 | 17.410 s | 30,167,040 bytes | 249,252,521 bytes |

The figures include the final timestamp/group metadata fields. [10k](performance-10000.json), [100k](performance-100000.json). Source-side payload budgets apply before Python decoding. Duplicate tracking is bounded per order; projections and exact quantile sorting use disposable disk storage. Output/disk use grows with sample count. No resident TCA process, polling or execution-path work is introduced on the 2-vCPU/1-GiB execution VM.

## Reproduction

Run from the repository root with its normal research/test dependencies and `PYTHONPATH=src`. The private original captures are acquisition inputs, not repository fixtures. Supply paths to the saved controller/portfolio databases and registered replay; never use live account endpoints. Output directories must not already exist.

```bash
PYTHONPATH=src python tools/validation/p21_03_execution_study.py \
  --controller "$CONTROLLER_SQLITE" --portfolio "$PORTFOLIO_SQLITE" \
  --funding-capture "$REGISTERED_REPLAY/captures/0" --output /tmp/p21-03-empirical

PYTHONPATH=src python tools/research/study_execution_capacity.py \
  --registered-replay "$REGISTERED_REPLAY" --output /tmp/p21-03-capacity

PYTHONPATH=src python tools/research/analyze_execution_tca.py \
  --normalized "$NORMALIZED_JSONL" --output /tmp/p21-03-normalized

PYTHONPATH=src python -m pytest -q \
  tests/research/test_execution_tca.py tests/research/test_execution_tca_capacity.py \
  tests/research/test_strategy_stress_adapters.py tests/research/test_strategy_stress_evaluation.py \
  tests/trading/test_paper_control.py tests/trading/test_incremental_paper_storage.py \
  tests/trading/test_portfolio_execution.py tests/trading/test_portfolio_accounting.py

PYTHONPATH=src python tools/validation/p21_03_analysis_performance.py \
  --orders 100000 --output /tmp/p21-03-performance.json

python -m venv /tmp/p21-03-nautilus-env
/tmp/p21-03-nautilus-env/bin/python -m pip install nautilus_trader==1.221.0
PYTHONPATH=src /tmp/p21-03-nautilus-env/bin/python \
  tools/validation/p21_03_nautilus.py --output /tmp/p21-03-nautilus.json
```

The normalized CLI accepts one order per JSONL record with `context`, storage-encoded `intent`, and `observations` containing storage-encoded `event` and optional `liquidity_role`. Explicit `fill_history_complete=true` is an evidence assertion, not an inference from a terminal snapshot. Store mode accepts `--store` and `--context` instead. Context benchmark objects carry `price`, `at` and `source`; all timestamps require timezone-aware UTC. Opportunity evaluation additionally requires `declared_at`, `at` and `benchmark`.
