# P19-06 — Causal regime-conditioned parameter research

## Protocol and current evidence

The protocol in `configs/research/p19_06_regime_optimization.json` is fixed before this campaign's validation or test account payoffs are computed. Implementation baseline: `7d7fb75f95ff71deca389e37ffee492996fc28bd`. Trend-three states condition parameters; volatility-two states condition risk budgets. No six-state mapping search or test-driven rescue is permitted.

The original NVDA hourly and P11 frozen raw inputs were not recovered from their named paths or the existing recovery index. This campaign instead binds existing immutable public-history version `8c8f6eff169ae73b1779c9cc6b6508e2b93e1ceb102275ff617d0820590be5c3`, BTCUSDT/ETHUSDT, as a new study, not a replication of those original inputs. Historical qualification remains `HISTORICAL_REUSE_PSEUDO_OOS`; current exchange rules are conditional historical execution assumptions.

The two nonoverlapping test windows are March–June and July–October 2024. Train-only thresholds and validation selections may update at the second fold; each final test arm retains one continuous account across both folds. The Grid anchor is fixed at account inception; state changes do not rebuild geometry, restart an exited strategy, or reset account history.

Primary hypotheses: positive mean paired daily net return D−A for Grid and ordinary signals, one-sided alpha 0.05 with Holm across both hypotheses. Other contrasts are secondary. A uses validation-selected fixed parameters and fixed additional risk budget; B selects trend parameter maps; C selects volatility budgets; D combines B/C without joint reselection. The static exposure-control scale is calibrated only on validation.

The methodological reference is [quant-research-framework](https://github.com/DaruFinance/quant-research-framework/tree/9418295328632fbd73759b895cf137eed43f8303), pinned at `9418295328632fbd73759b895cf137eed43f8303`: causal historical regime features, fixed walk-forward cadence and window-local frozen parameter rotation. No QRF account or walk-forward implementation is copied.

Grid reuses existing Paper/BudgetGrid execution and its full-position budget exit without auto-restart. Ordinary signals select between the two existing dual-MA horizon definitions, retaining their original covariance-aware risk ceiling. Grid entry factors are 0.5/0.75/1.0; high-volatility budgets are 0.5/0.75/1.0 and low-volatility budget is 1.0. Sparse or unavailable states use the frozen fixed-parameter baseline and fixed budget.

The train-fitted classifier, immutable mapping selector and scheduled Grid policy are implemented. Focused classifier/CSI500 compatibility tests passed (40), selection tests passed (6), and Grid schedule/funding tests plus existing budget regressions passed (32). Funding uses the existing Paper settlement seam before same-time observation/fills; this optional funded path requires zero initial inventory, as used by this protocol. Funding-absent endowed-account behavior is unchanged.

The study orchestration persists full validation candidate panels, scoped overfitting diagnostics, frozen fold policies and a selection lock before held-out account execution. Synthetic validation is running the predeclared 100 null and 20 positive seeded repetitions through existing signal execution. Replay-adapter integration tests passed (3), including direct-engine equivalence and independent cash reconciliation; statistical orchestration tests passed (2). The first historical attempt stopped during Grid validation input admission: actual settlement timestamps include sub-hour instants, whereas the initial optional funding adapter required exact hour opens. All three failed fixed candidates and reasons are retained. The corrected iterator preserves actual chronological timestamps before each close-time observation/fill, including multiple settlements and exact close-time ties, without rounding or deleting settlements. Eight Grid/replay integration tests pass. The second attempt completed both Grid validation replay sets and first-fold signal validation, then stopped in second-fold Grid diagnostics because the spectral participation ratio rounded below its mathematical lower bound 1. The shared spectral estimator now bounds floating-point results to its mathematical range [1, candidate count]. A third attempt reuses completed validation accounts from the identical protocol, preserving full source artifacts and all failed attempts; only missing validation replays are executed. No held-out result had been computed at this correction. The completed numerical campaign is preserved under `historical/`; declared-seed synthetic results are in `synthetic.json`, with superseded diagnostic seeds retained separately.

## State and inference definitions

Trend strength is the signed 168-hour simple trailing return; the symmetric RANGE band is the training 0.33 quantile of its absolute value. Exact band boundaries are RANGE. Realized volatility is the 24-return unannualized sample standard deviation; training median is the threshold, with equality LOW. Fitting requires at least 100 jointly valid observations. Missing or incomplete windows remain UNKNOWN. State counts, contiguous run lengths and transitions are reported separately for trend and volatility; UNKNOWN breaks known-state transitions.

Candidates are ranked by complete validation-account mean net daily return, with declared-order ties. Trend assignments with fewer than 24 validation observations fall back before enumeration; declared identities remain in SearchEvidence even when effective maps duplicate. Risk selection similarly requires 24 HIGH observations. No state-subset return stitching is used. Each family includes the fixed candidate, trend map or high-volatility multiplier actually compared; prior unrecorded tuning is not invented as a trial count.

HAC lag 20 and moving-block bootstrap length 20 use the full paired daily net-return sequence. Stationary bootstrap mean block length 20 resamples synchronized arm rows for mean, annualized Sharpe, maximum-drawdown and CVaR95 differences. Bootstrap repetitions are 2,000 and seed 1906. Primary one-sided HAC p-values are Holm-adjusted across the two strategies; ten secondary contrasts form a separate family. Percentile bootstrap intervals are not null p-values. Validation-only PSR/DSR, CSCV/PBO, multiple-testing haircuts and minimum track/backtest lengths use the existing P19-01 evaluator; IID Sharpe asymptotics are explicitly distinct from dependence-robust OOS inference.

## Reproduction and artifact contract

Run these historical commands from the original implementation checkout in the Python 3.14 research environment, with separately authorized inputs. The original synthetic controller is preserved in FactorLab-Research `projects/research_workflows/snapshot/tools/research/validate_regime_optimization.py`; its complete original test is in `reproduction/p19-06/snapshot/tests/research/`. Current public synthetic integration tests do not run the historical 100/20-repetition campaign.

```bash
PYTHONPATH=src python tools/research/run_regime_optimization.py \
  --data <versioned-binance-hourly-root> \
  --specification configs/research/p19_06_regime_optimization.json \
  --output <new-empty-output-directory>
PYTHONPATH=src python tools/research/validate_regime_optimization.py \
  --output <new-synthetic-json>
```

Outputs are exclusive-create. `protocol.json` binds the configuration; `fit-and-support.json` retains training thresholds and pre-enumeration support; `declared-search.json` records attempted identities before evaluation. Completed `selection.json`, complete candidate daily panels and scoped `overfitting.json` preserve selection evidence; all-invalid searches write `failed-search.json`. Replay-keyed validation accounts avoid duplicate effective work without deleting declared identities. `selection-lock.json` precedes every held-out replay. Each final arm writes daily equity/cash/exposure/fees/funding, actual fills, budget events and metrics; `inference.json` contains paired estimands, intervals and family corrections. No production worker or execution API is added.

## Synthetic controls

The first 100-null/20-known-advantage diagnostic used seed ranges 0–99 and 10000–10019, revealing an implementation mismatch with the predeclared base seed 1906. Its results below are retained as superseded diagnostics, not the declared campaign. The corrected run uses 1906–2005 and 11906–11925, without changing process parameters, candidate sets or selection. Both runs use the existing dual-MA/CASH signal and account engines, separate from the historical candidate universe. The classifier sees only generated prices, not latent process labels. Under IID null returns, mean paired OOS improvement was −0.00009365 per day (normal 95% interval across independent seeds [−0.00017334, −0.00001397]); 5 runs improved, 12 deteriorated and 83 tied. The strictly-positive fraction was 5/100, Wilson 95% interval [0.02154, 0.11175]. This sign fraction is not a hypothesis-test false-rejection rate. Under persistent alternating drift, all 20 runs improved: mean paired daily improvement 0.00277766, normal 95% interval [0.00234017, 0.00321516]; positive-fraction Wilson interval [0.83887, 1]. Negative and tied outcomes remain in the numerical artifact.

The declared base-seed-1906 campaign completed in 287.41 seconds. IID null: mean paired daily improvement −0.00007747, normal 95% interval [−0.00013588, −0.00001906]; 0 positive, 9 negative and 91 tied runs, positive-fraction Wilson interval [0, 0.03699]. Known advantage: mean paired daily improvement 0.00325724, normal 95% interval [0.00286627, 0.00364820]; all 20 positive, Wilson interval [0.83887, 1]. The process with persistent drift is detectable while the null does not create a positive average advantage.


## Delivery

Implementation commit: `313ecdbe`. Independent [Draft PR #356](https://github.com/Wind-Maker1001/FactorLab/pull/356); no automatic merge. Numerical evidence is delivered in the accompanying evidence commit.

## Historical account results

All arms span the same 245 UTC days (2024-03-01 through 2024-10-31), with initial capital 10,000 USDT, 3 bps fees and 2 bps adverse slippage. Each arm is one account across both test folds; there is no terminal liquidation.

| Ordinary signal | Net return | Sharpe | Max drawdown | CVaR95/day | Mean gross exposure | Fills | Fees / slippage / funding (USDT) |
|---|---:|---:|---:|---:|---:|---:|---:|
| A | 5.077% | 0.634 | 6.679% | 1.358% | 17.244% | 231 | 66.30 / 44.42 / −145.52 |
| B | 2.196% | 0.312 | 9.009% | 1.432% | 17.475% | 240 | 71.74 / 48.07 / −147.39 |
| C | 2.260% | 0.334 | 9.131% | 1.289% | 14.455% | 238 | 67.99 / 45.57 / −134.02 |
| D | 1.178% | 0.204 | 10.328% | 1.296% | 14.516% | 249 | 69.84 / 46.81 / −135.11 |
| STATIC | 4.475% | 0.639 | 5.487% | 1.132% | 13.634% | 223 | 54.82 / 36.73 / −129.98 |

D−A mean paired daily net return is −0.00015711. HAC 95% interval is [−0.00035895, 0.00004474], greater-direction p=0.93644 and primary-family Holm p=1. Moving-block interval is [−0.00040514, −0.00002153]; stationary interval is [−0.00039207, 0.00004957]. The methods differ in interval endpoints, but none supports the declared positive-improvement hypothesis. D has lower average exposure yet worse cumulative return and drawdown than A and STATIC. No candidate or threshold rescue was performed.

Grid A/B/C/D/STATIC all end at 10,000 USDT with zero fills, fees, funding and exposure. All pause permanently at the March 13 breakout; subsequent fold changes do not restart them. The Grid paired return is identically zero: HAC reports DEGENERATE_VARIANCE, Sharpe is undefined, and zero-width bootstrap intervals do not constitute evidence of improvement. The five seeded BUY orders total 0.020 BTC; the highest buy limit is 59,966.70 while every eligible close before expiry is at least 61,063.90. Close-quote execution therefore cannot fill them. They expire after the existing 100-bar TTL on March 5; expiry_reseed_limit=0 leaves no orders, and the later March 13 close 73,511.40 exceeds the fixed upper boundary 73,443.96. Intrabar lows are not executable quotes in this frozen engine. This is a natural no-entry lifecycle, not a schedule/funding defect. This run does not supply traded historical Grid switch-cost evidence; actual-fill switching and funding conservation are covered by the integration tests. TODO: a separately predeclared traded historical Grid replication is required before claiming representative historical path-dependent effectiveness; do not alter this revealed test protocol to obtain entries.

First-fold signal selection degenerates to the fixed 24/168 candidate and risk multiplier 1. Second-fold B uses 72/504 only in DOWN, while C uses HIGH multiplier 0.5. STATIC validation scaling is 1 then 0.632148, not calibrated on test exposure. Grid fixed entry factors are 0.5 then 1; second-fold trend mapping is (0.5,1,0.5), HIGH multiplier 0.5. First-fold Grid validation has no baseline exposure, so STATIC is explicitly marked NO_BASELINE_EXPOSURE with zero scale.

## Search evidence, performance and verification

Each Grid fold declares 3 fixed, 27 trend and 3 risk candidates; each signal fold declares 2 fixed, 8 trend and 3 risk candidates. Effective validation replays are 31/32 for Grid and 11/12 for signals. Full candidate identities and negative outcomes remain in the per-family artifacts. Grid first-fold overfitting diagnostics are unavailable for zero variance; second-fold Grid CSCV is unavailable for degenerate splits. Signal fixed-family PBO is 0.4571/0.6857, and risk-family PBO is 0.6571/0.7714. These validation diagnostics do not override the negative held-out comparison. MinBTL is 98.60 observations for two trials and 265.46 for three, compared with only 60/61 validation days; individual MinTRL and DSR results, including nonpositive-excess-Sharpe cases, remain in each overfitting artifact.

The completed resumed campaign took 2,889.15 seconds with peak working set 268,693,504 bytes (256.25 MiB), Python 3.14.0, NumPy 2.3.4 and pandas 2.3.3. This excludes earlier validation work reused from the interrupted campaign. Each 245-day Grid account took 524–584 seconds; each signal account took 0.256–0.275 seconds. The immutable schedule avoids copying/hashing all schedule rows per event; no new execution engine or accelerator was added.

Regression evidence: 272 existing causal/Python-Zig/WFO/signal/statistical tests passed in 129.61 seconds, with no skips; 81 Grid/account integration tests passed in 14.03 seconds; 49 new classifier/selection/data/synthetic/study tests passed in 8.57 seconds. Subsequent loader-default/synthetic regression passed 16 tests in 5.84 seconds. The final spectral-bound and orchestration regression also passed. A read-only integration review found no verified defects in timing, fold handoff, account continuity or statistical scopes.

The ordinary-signal historical result is negative for regime conditioning. Grid historical benefit is uninformative because it never trades; its paused lifecycle is preserved rather than rescued after viewing test results. Current exchange rules remain conditional, the historical universe is reused pseudo-OOS, and neither OI nor on-chain retrospective snapshots enter the classifier or strategy. All changes are offline research only.
