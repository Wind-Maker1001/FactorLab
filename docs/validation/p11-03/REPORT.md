# P11-03 — Multi-market mechanism research

## Frozen economic question

Do causal trend, reversion, cross-sectional and risk-control mechanisms survive fees, slippage, realized funding and shared-account execution, rather than merely rank well on reused history?

The [frozen contract](../../../configs/research/p11_03_multi_mechanism_frozen.json) pins 24 candidates, two parameter neighborhoods per mechanism, a 10,000 USDT account, 1× maximum target gross and 15% ex-ante annual volatility target. Historical rules are conditional current-rule assumptions, not audited historical exchange rules. Independent post-candidate-freeze OOS must accumulate at least120 complete days; historical rolling tests cannot substitute for that requirement.

## Data qualification

[Data qualification](data-qualification.json) retains complete responses, exclusions and observed coverage. BTCUSDT, ETHUSDT and SOLUSDT each have26,304 consecutive closed hourly bars and3,288 observed funding events, including settlement mark prices. The scored panel uses only full UTC days. Public raw responses and request receipts are retained externally with the pinned source files.

NVDAUSDT is excluded from the common primary panel: its first returned hourly bar and four funding events precede the current exchange metadata's onboard time. The original records remain retained. Its previously audited windows were already consumed by R10/R11/S02-F01 and P10-04, and cannot be relabeled fresh.

Current exchange-rule snapshots do not establish historical minimum-notional, precision or fee-tier validity. The frozen baseline assumes5bp per-side fees plus3bp adverse slippage, applies actual observed funding, and reports doubled-friction and execution-stress cases. These are conditional economic scenarios, not observed L2 realizations.

## Validation protocol

Expanding folds use365 training days,7 purge days,90 validation days,2 embargo days and60 test days, stepped by60 days. Each validation-selected finalist list is persisted before opening its test. Tests are disjoint; positions start from cash and pay terminal liquidation costs. Unfilled residuals are recorded rather than forgiven. Signals use only closed history and execute at the next bar open.

All24 definitions remain in the comparison family, including failures and nonfinalists; market/fold/comparator claims are counted conservatively. Four validation-rank policies can be followed through all test folds without inventing returns for windows where a particular mechanism was not selected. A mechanism-only correlation matrix uses actual common observations, never fills its absent OOS windows with cash.

PaperBroker supplies the shared collateral, fill and funding accounting. Ranking signals are executed in one multi-asset account, with sells preceding buys, previous-bar volume limits and quantity/notional rules. Partial remainders are canceled and explicit future rebalance signals can retry. Filled-order participation alone is not used to certify intended capacity.

## Execution and research state

The contract and runnable implementation are being frozen before formal execution. Numerical results will be recorded after the provenance-built registered task completes.

- Independent OOS: `INSUFFICIENT_FRESH_OOS`.
- Deployment candidate: none.
- TODO: Complete registered historical execution, market/generalization diagnostics, risk convergence, retained incumbent replay, and financial interpretation before final publication.

## Reproduction

Acquire public GET-only inputs with `tools/research/acquire_multi_mechanism_data.py`. Prepare explicit inputs using:

```sh
python -I tools/research/run_multi_mechanism_study.py --stage freeze --config configs/research/p11_03_multi_mechanism_frozen.json --data <public-data-root> --output <new-input-directory>
```

Frozen inputs use `definition.json` plus `data.npz`. Build the commit-pinned research wheel with `tools/research/build_research_wheel.py`, install it in an isolated research environment, and submit an allowlisted `multi_mechanism` task with `parameters={"stage":"history"}`, `device="cpu"` and those two named inputs. Existing registered Monte Carlo tasks and numerical engines handle supported accelerator work; historical Paper execution is CPU-only.
