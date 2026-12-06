# P22-03 research data

The preparation entry point is `tools/research/p22_03_studies.py`. It reads existing version manifests and their bound parquet objects; it neither acquires data nor runs estimators. `PROTOCOL.json` freezes this study's model family before fitting. All real inputs are previously examined historical evidence, not fresh validation.

## R1: conditional funding mechanism

| Venue | Archive root | Frozen version | Symbol | Observed hourly bars / funding events |
|---|---|---|---|---|
| Gate | `E:/FactorLabData/research/p21-01/gate` | `df85bdfacc731debd7801fb89a2de1aa993bc35baffaffc71848fffc424590e8` | `GATE__BTC_USDT` | 2160 / 270 |
| Bitget | `E:/FactorLabData/research/p21-01/bitget` | `8cb44525122304fc062cea330a971ef9be1262d8921e02aa8b78423b0c04084d` | `BITGET__BTCUSDT` | 2160 / 268 |
| Binance | `T:/FactorLab-archives/P14-03/binance-hourly` | `d24299b8dd75f0b731db8a20225d3aeee1089e9aa2230e7e82ea3c7017f8ef6a` | `BTCUSDT` | 2064 / 258 |

The inherited window is `[2026-09-07, 2026-12-06)` UTC. Binance ends at the December 1 23:00 hourly bar; the later archive head is not substituted. Gate and Bitget cover 90 days, Binance 86. The identities are linear BTC/USDT perpetuals, not a common executable or account contract.

Funding regressors use only exact shared timestamps, preserving the original milliseconds/seconds. Gate's first event is 00:00:03, Binance's 00:00:00.004 and Bitget's first observed event 16:00:00. No settlement-clock equivalence is inferred. The counts of exact shared observations are 225, 107 and 126 for Gate–Bitget, Gate–Binance and Bitget–Binance. No missing settlement is filled with zero.

The dependent variable is the future change in the log relative hourly close. A bar becomes usable at the next whole UTC hour after its `open_time`; origin and horizon endpoints use that completed-hour grid. Reindexing preserves absent bars. Price controls use the same relative close level, 72 historical hourly return observations, and 24-hour observed USDT quote turnover. The common-market regressor is the arithmetic mean of the three venues' previous 24-hour BTC log returns, not the future market return. Quote turnover is an observed activity control; it does not measure executable depth, spreads or market impact.

Protocol version 2 adds nine controlled left-venue own-return tests (one per ordered pair/horizon), distinct from the nine controlled relative-return tests, plus three descriptive funding-by-volatility interaction specifications fixed at 24 hours. This amendment precedes all P22-03 fits. Nested funding-only and conditional models share each pair/horizon's complete conditional-control sample. Candidates, variable-specific missingness, full event calendars, unmatched events and excluded rows remain available in preparation artifacts. Actual eligible counts before any fit are:

| Pair | 8h | 24h | 72h |
|---|---:|---:|---:|
| Gate–Bitget | 214 | 214 | 214 |
| Gate–Binance | 107 | 106 | 103 |
| Bitget–Binance | 125 | 124 | 121 |

Gate–Bitget excludes 11 origins with unavailable three-venue historical market controls at the Binance tail; endpoint exclusions overlap that set for longer horizons. Bitget–Binance additionally loses one origin without 72 historical hourly returns. Exclusion counts by variable are not disjoint sample losses.

Gate/Bitget historical publication times remain unknown; acquisition timestamps do not prove decision-time availability. Their settlement marks are entirely absent. Historical rule vintages, matched execution quotes, fees, collateral and transfer conditions remain unresolved. These inputs support conditional historical association, not strict PIT prediction, causal identification, synchronized settlement or net carry profitability.

## R2: historical cross-sectional eligibility

The existing Binance archive head `f2896939fe0e36bc5894981fb0708667fcf1d1d1e7466a8c0ce863c9c0522b26` contains 30 symbols with histories beginning as early as November 2022. It contains late starts (ARB March 2023; SUI May 2023), an EOS endpoint in May 2025 and a large FTM gap. It is therefore more than a current-date return snapshot, but its own identity explicitly says `CONDITIONAL_UNIVERSE`, `FIRST_THROUGH_LAST_OBSERVED;NOT_LISTING_HISTORY` and `ACQUISITION_RECEIPT_ONLY;NO_HISTORICAL_KNOWLEDGE_TIME_INFERENCE`.

The existing `cross_sectional_workflow.qualify_universe` machinery records decision-time eligibility without current-status historical admission, while explicitly retaining `historical_listing_and_exit_inventory_complete=False`. Observable history and trailing feature eligibility cannot establish completeness of historical entrants/exits, original publication time or revision vintages. CSI500/BigQuant inputs retain their previously identified weights/availability/revision/tradability gaps.

R2 real research remains `DATA_LIMITED`: the chosen scope preserves the genuine historical membership/availability gap rather than substituting a conditional observed subset. Fama–MacBeth and panel engineering/numerical validation are separate from real R2. No current universe is silently projected backward, and controlled data cannot substitute for the requested real R2 study.

## R3: SEC and controlled events

The original SEC root is `E:/FactorLabData/research/p21-01/sec`, version `411c1ce710dd665f492250f69634da6b8bb6bb122cf4b6faf49a9aae0a247212`, with issuer `SEC__0000040545`. The approved evidence audit identifies only the original filing and its amendment. Accession acceptance establishes filing availability, not the first public earnings announcement. A qualified real return panel and matching historical exchange-session calendar have not been bound to those events. Real financial conclusions remain `DATA_LIMITED`.

Engineering preparation separately produces 12 explicitly synthetic issuers and 260 supplied artificial UTC sessions. The supplied clock intentionally makes no claim to US exchange holidays. Timestamped events span before-open, intraday and after-close cases; a repeated issuer overlaps an event window; a date-only event exercises the frozen exclusion policy. The deterministic return generator is independent of external data, and every definition labels this sample `CONTROLLED_SYNTHETIC_NOT_FINANCIAL_EVIDENCE`.

## Preparation artifacts

The CLI accepts archive roots as arguments rather than embedding drive locations in model definitions. `definitions.json` binds frozen versions and partition object identities, relative input filenames, full hypothesis/failure denominator, design metadata and method options. Candidate tables retain exclusions; eligible parquet tables are the common nested estimation samples. R3 returns/events/calendar have separate relative paths. `fits_executed` remains zero during preparation.

Reproduction, using a new empty output location:

```text
python -I tools/research/p22_03_studies.py --gate E:/FactorLabData/research/p21-01/gate --bitget E:/FactorLabData/research/p21-01/bitget --binance T:/FactorLab-archives/P14-03/binance-hourly --protocol docs/validation/p22-03/PROTOCOL.json --output <new-output-directory>
```
