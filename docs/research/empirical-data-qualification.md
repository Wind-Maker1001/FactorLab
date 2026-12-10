# Empirical research and data qualification

Historical reproducibility, input qualification, executable account performance and independent confirmation answer different questions. A reproducible positive backtest is not financial admission. The restrictions below describe the original studies, not permanent restrictions on future research.

## Current qualification rules

- Bind authorized input provenance, versions and availability at each decision;
  RAW, ADJUSTMENT, STATUS, PIT, SOURCE_BINDING and FORMAL remain separate claims.
- Preserve unsuccessful estimations, unavailable returns, unresolved causes and
  original multiplicity families. Missing economic evidence is not zero.
- Current acquisition/discovery contracts are documented in [asset discovery](../data/ASSET_DISCOVERY.md)
  and [data governance](../data/DATA_GOVERNANCE.md); software execution does not
  certify input availability, capacity, performance or formal admission.

## Historical research index and reproduction identity

The study sections below retain historical scope and negative results. Every
study-specific command is a reproduction identity for its recorded original
checkout and authorized inputs, **not an installation-time promise that the
current public package includes that tool**. Use the original source commit or
Research's documented migrated path; do not substitute a new implementation for
a frozen receipt. Specific definitions, parameters and experimental reports belong
to the [Research migration scope](repository-boundary.md#完整模型策略解耦待办).

## Earlier signal-to-execution and technical-strategy evidence

P3-R14/R15 are `SYNTHETIC / SOFTWARE_ONLY`, not real-market financial evidence. Minimum-variance allocation did not consume model scores, so different RankICs producing the same NAV (0.986201635; equal-weight 0.989443554) was expected. On the synthetic P3-09 score experiment, all four portfolios lagged the +11.0237% market benchmark; prediction coverage 65/110 calendar slots (59.09%) made RankIC inference insufficient. P3-12's four original models had no Holm-adjusted positive excess over equal weight; a passing Random29 control and high shuffled-Ridge RankIC showed the sample could not separate all negative controls. A smaller retrospective test family must not replace the original family to claim robust alpha. In R15's disclosed synthetic liquidity grid, 100,000 yuan at 2% participation filled 11.19% of requested shares and returned .3639%, versus 1.5435% unconstrained; at one million yuan, fill rate was .8690% and return .03738%. These demonstrate execution transmission, not real capacity.

P5-R01/R02 actually consumed CSMAR prepared-v4 601857.SH, 487 observations in 2017–2018 (244 warmup, 243 research sessions), manifest `d77417709364d664f1041418c51a434e836a72cbebbc53f7b2158556478ccb64`. Initial cash 100,000 yuan, long-only 100-share lots, next-open execution, 3 bp commission/minimum five yuan, 5 bp separately charged slippage and 10 bp sell stamp duty. MA5/20 returned +2.487604%, versus buy-and-hold −10.903606%; drawdowns −16.268838%/−22.805724%, Sharpe .229223/−.329048. These are raw-price returns net of trading costs, not total returns: incomplete corporate actions were not silently zeroed. R02's six fixed default-parameter strategies were not a parameter search; a retrospective best strategy did not establish stable advantage.

P5-R03 froze 12 economically related pairs over 2015–2018. Of 72 candidate-folds, one passed nominal screening and zero survived the per-fold 12-test Bonferroni sensitivity. The single ICBC/CCB training EG p=.005383 exceeded .05/12=.004167; frozen-residual test ADF p=.805620 and fitted beta drift about 69.13% did not support persistence. Default |Z|≥2 generated four complete observation events, one recovery. Z recovery need not be economic spread profit; borrow availability, recalls, eligibility and fees were unknown, so account returns were not computed, rather than recorded as zero.

P6-R01 froze 22 securities /54 eligible security-year accounts /324 strategy outcomes over 2016–2018 before calculating returns. No active strategy demonstrated stable absolute and benchmark-relative advantage across years and industries. Bollinger beat buy-and-hold in only 44.44% of accounts and its mean could become negative after removing one security. CTA's mean exposure was 5.73% and mean return negative: low drawdown did not establish stronger timing. RSI's +18.98% in 601857/2018 was the best of 19 that year, while only 3/19 RSI accounts were profitable and their mean return was −9.98%. All results retain `RAW_PRICE_RETURN_NET_OF_TRADING_COSTS`; no synthetic aggregate portfolio or investor total return follows from independent-account averages.

Reproduction: P5-R01 `tools/research/run_exploratory_real.py --config configs/exploratory_real_601857_2018.json`; R02 `tools/research/run_real_strategy_comparison.py --config configs/research/p5-r02-601857-2018.json`; R03 frozen `configs/research/p5-r03-real-pairs.json`; P6 `tools/research/run_strategy_robustness.py --config configs/research/p6-r01-strategy-robustness.json` with original D01 release/source roots. P6 input manifest `800d8413ee7d2b0adc90adde6b38f5b290f12cd08189515afecf49268bde876a`, market snapshot `795d567e6ae3af6d96c7ab454f2dae4ca6f07f3cb481a934327a1b3c10d90611`. Original reports at snapshot `433cd82`: `docs/validation/p3-r14/REPORT.md`, `docs/validation/p3-r15/REPORT.md`, `docs/validation/p5-r01/REPORT.md`, `docs/validation/p5-r02/REPORT.md`, `docs/validation/p5-r03/REPORT.md`, `docs/validation/p6-r01/REPORT.md`. Recover their exact definitions and input identities through the history index below.

## P11-03: multi-market mechanisms

The frozen panel used BTC/ETH/SOL (26,304 hourly bars and 3,288 observed funding events each), 10,000 USDT, 1× gross exposure, a 15% annual volatility target, 5 bp fees and 3 bp adverse slippage. NVDA was excluded because available bars/funding predated current onboard metadata. Twenty-four candidates used ten folds of 365 training / 7 purge / 90 validation / 2 embargo / 60 test days, stepped 60 days: 600 historical test days, 165 successful paths and 15 failures.

Frozen rank returns were −4.45%, −7.29%, +2.63%, −26.48%; drawdowns 14.96%, 15.91%, 14.25%, 34.26%. The positive third rank was not a retrospectively selectable winner. All failed Champion gates: `INCONCLUSIVE_NO_DEPLOYMENT_CANDIDATE`, `NO_FROZEN_CANDIDATE`, not merely a candidate awaiting 120 days.

F01 evaluated 1,620 overlay cells and 48 primary contrasts without confirmed incremental overlay value. The 10% volatility overlay was identical to a static calibrated-exposure control; market-state improvements were descriptive, not multiplicity-confirmed alpha.

The original 15 buy-and-hold failures occurred when funding depleted cash minus entry-collateral availability; unrealized profit did not replenish that buffer. F02 strict BH-A terminated/defaulted in 5/10 base folds and 6/10 stressed folds. Full-calendar investable returns are undefined for those paths: do not discard failures or fill them with zero returns. Reserve BH-B completed all 30 paths; its 600-day index returned −3.22% base, −4.46% doubled costs, −5.63% execution stress, with drawdowns 55.45% / 55.70% / 55.58%. No significant paired superiority over executable BH-B was established. The separate 10-USDT NVDA incumbent ended at 7.583242 equity (−24.17%, 26.99% drawdown) base and 5.843080 (−41.57%, 45.60%) doubled; these mechanics cannot establish 10,000-USDT capacity.

Reproduction uses the original checkout and authorized inputs, not the current public tool paths. Original tool sources are preserved in FactorLab-Research under `projects/funding_carry/multi_mechanism/`. Reproduction identity: `configs/research/p11_03_multi_mechanism_frozen.json`, `tools/research/run_multi_mechanism_study.py --stage freeze`, registered `multi_mechanism` batch tasks and supplement manifests. Original execution commit `047c60eb2c5d397a86d7b5618308cce4e00f13ef`; supplements `79c26dbdb424efc1e8a3f5926e90f26d1cf7ee55`.

## P11-05: cross-sectional factors and completed neutrality repair

The survey covered 30 symbols, 919 requests (918 successes; one OP transport failure), 41,638 complete asset-days; execution was restricted to 26 assets. Forty-two definitions × two transforms × three horizons produced 756 hypotheses. Thirty-five Holm-significant IC rows are not 35 independent factors; no corrected top-minus-bottom return premium was established.

Ten folds contained 7,840 validation identities and 5,712 unique targets. Original frozen ranks returned −52.01%, −46.27%, −16.24%, −18.94%, with drawdowns 53.00%, 48.34%, 42.54%, 42.76%. All lost under all four cost/funding cases; none of 128 paired comparisons was Holm-positive. All 992 original audited captures passed the 1e−6-USDT accounting tolerance.

The original neutrality-buffer construction underfilled sides. F01 repaired it as a separately identified supplement, preserving the original experiment. It evaluated 3,360 full paths (3,314 validation and 3,244 test paths); 18/40 selected test targets changed. Same-identity repaired returns were −50.58%, −45.07%, −16.81%, −18.94%; repaired/reselected ranks −49.53%, −27.11%, −17.36%, −40.12%. Best neutral-method diagnostic returns were −36.99% notional, −28.39% beta and −6.84% risk-budget. None of 152 Holm-family comparisons established positive improvement. Target residual maxima were 8.61e−13 notional and 3.06e−16 beta (tolerance 1e−10); target neutrality is not realized neutrality. The supplement records 3,394 passing audited captures, not a claim that every capture was newly rerun in its final revision.

The repair and conditional historical research are complete within the supplement scope; the result remains `NO_QUALIFIED_CHALLENGER / NO_FROZEN_CANDIDATE`, `CHAMPION_PROMOTED=false`. Superseded descriptions of the defect as awaiting repair do not describe F01. Reproduction binds `configs/research/p11_05_cross_sectional_frozen.json`, `tools/research/run_cross_sectional_factor_research.py`, the original input manifests and the separately identified F01 inputs in the P11-05 archive. Remediation entry points include `tools/research/run_cross_sectional_remediation.py` and `tools/research/complete_cross_sectional_remediation.py`; preserve the recorded target-reuse/audit identities rather than treating every reused capture as a rerun. Do not combine original and repaired ranks into a new selection experiment.

## P10-04: equity trend performance and concentration

In the reused 2023-01-03–2026-11-23 eight-name universe at 10 bp per side, V179 returned +186.98% (31.25% CAGR, 1.78 Sharpe), V182 +177.19% (30.08%, 1.75), V69 +38.83% (8.83%, 1.84), versus S&P total return +98.78% (19.39%, 1.24). SNDK contributed 68.9%, 65.3%, 56.1% of their respective dollar profits. Ex-SNDK V179/V182 returned +68.62%/+70.05%, below S&P +98.78% and 70%-QQQ +93.22%.

Twenty-year V179 return fell from +748.20% to +397.09% ex-SNDK, versus S&P +620.36% and 70%-QQQ +675.28%; SNDK generated 51.6% of profit despite only 440/5,032 sessions. Low-beta crisis defense existed, but the sideways regime (44% of days) had negative annual mean return. V179 CAGR fell from 11.30% at 10 bp to 8.56% at 30 bp and 5.88% at 50 bp; adverse intraday execution gave 3.73%. V182 did not establish superiority to V179. With the 182-trial family, ex-SNDK main-window DSR probabilities were .33/.34/.38 and the historical challenge .15. These windows are `HISTORICAL_REUSE_PSEUDO_OOS`; formal admission remained blocked. Reproduce the archived `target/normal`, `twenty` and historical-challenge definitions through `tools/research/run_external_strategy_validation.py` with `configs/research/p10_04_external_validation.json` and the original source identities, not a newly selected universe.

## DQ and P10: coverage is not semantic certification

DQ-C01 registered 146 assets / 156 source-isolated logical tables / 3,550 shards. Actual full-field reads covered 3,507 shards; 43 older market shards had only scoped inherited evidence. CSMAR/CNRDS actually scanned 149,459,419 rows across 306 members; BigQuant read 450,958,087 rows across all 3,201 Parquet shards. These are different coverage denominators, not an absolute local-data census. BigQuant key outcomes were 20 exact candidate keys, 16 resource-blocked and 25 contract-unknown; CSMAR/CNRDS retained 21 candidate-conflict tables. No vendor business-key certification follows from candidate uniqueness.

CSI500 2021-09-13–2026-09-11 comprised 1,211 sessions, 932 codes, 605,500 member-days:

| Source | Unique nonempty OHLC matches | Missing keys | Missing OHLC |
|---|---:|---:|---:|
| BigQuant | 604,644 | 292 | 564 |
| CSMAR | 605,481 | 19 | 0 |
| CNRDS | 578,859 | 26,641 | 0 |

The sole `READY_SCOPED` price object was CSMAR 601857.SH, 2017–2018, 487 observations; this does not certify other assets/providers or old DataFrame entry points. Substituting end-period membership would lose 432 codes / 216,902 member-days. Industry joins omitting classification system expanded 11,500 member-days to 34,500 rows. Of 885 linked financial records, 885 were `PIT_UNKNOWN`; 22 later corrections identify possible backfill risk, not demonstrated model leakage. Sixteen corporate-action events included two verified implementations and zero verified actual payments. P9's nine candidates / 14 account-event intersections are not additional independent events. Missing payment/tax/completeness evidence prevents investor total-return or after-tax claims; unknown cash flows are not zero.

P10-D01 reproduced 84,514 ambiguous January-2021 CNRDS keys in 169,028 native rows: 79,214 value conflicts, 5,300 identity ambiguities, zero exact duplicates and zero proven overlapping exports. Actual nonempty numeric conflicts occurred in 19,687 keys (overlapping the classifications). No key was safe to normalize. All 169,448 checkpoint rows matched original workbook positions; the duplicates were native, not extractor duplication. This January scope has no overlap with the later CSI500 member window; its three-source intersection remains 578,592. `UNRESOLVED=0` content classification does not close the supplier root cause.

P10-D02 classified 4,935,142/4,972,487 amount mismatches (99.249%) as compatible with explicit quantization/precision signatures; 37,345 remained unexplained. A numerical relationship is not a supplier precision contract and does not erase a mismatch. Tail differences included 1,515,930,836 yuan and 507,951,144.90 yuan. For 135,074 days all four OHLC fields differed; six additional zero-volume days differed only in open/high/low. Fixed cash-dividend transformations matched 80/80 fields for 600565, 92/92 for 600578, 74/80 for 300682. These demonstrate scoped next-ex-dividend price-basis relationships, not global adjustment certification; future corporate actions cannot be treated as historically available raw-price information. No new financial normalization was approved.

Reproduce from version-bound private native checkpoints, not rounded public aggregates: `tools/data/cnrds_duplicate_audit.py` with `--checkpoints`, `--archive`, `--private-output`; P10-D02 `profile_market_differences.py partition`, `profile`, targeted scripts, `p10_d02_refine_amount.py`, `p10_d02_finalize.py`. DQ-C01's matrix binds accepted commit `92c2516e408ddbd76cd94cdf1c3b8178d81c3d1f`. TODO: obtain vendor vintage/precision/price-basis contracts, historical issuer identity and actual payment/tax evidence before expanding those qualified scopes.

## P9: bounded delisting valuation scenarios

The strict frozen LightGBM account remains 45/243 source sessions, 44 close-ledger rows, last close 2023-05-18; its first block is `UNQUALIFIED_HELD_CLOSE` on 2023-05-19/000540.SZ. S01 initially added only one conditional session. S01B later supplied a date-bounded execution-state contract and extended each scenario to 64/243 sessions (45 strict +19 conditional), stopping before 2023-06-15 for reassessment. This is not a completed strict fold.

All scenarios start from NAV 929,010.2471 yuan, cash 1,194.2471 yuan and 133,700 shares. The 2023-06-14 results are:

| Scenario | NAV (yuan) | Conditional return | Maximum drawdown |
|---|---:|---:|---:|
| A: 0.40 carry assumption | 928156.213364 | −0.091929% | −3.998254% |
| B1: hindsight 0.11 from May 19 | 892135.614392 | −3.969239% | −6.162395% |
| B2: public-time 0.11 from May 22 close | 888209.773264 | −4.391822% | −5.969162% |
| C: zero-value stress | 877613.880612 | −5.532379% | −7.792260% |

All retain original shares and unsettled rights; zero book value does not cancel shares, create a sale or settle cash. B2 first consumes 0.11 on May 22 close, not its opening budget. B2 ends 3,925.841128 yuan below B1 despite identical terminal valuation: other-security gross path difference −3,992.160000, saved fees +41.623952 and saved slippage +24.694920. This is account feedback/path dependence, not alpha or a terminal markdown alone. S02 reconciled daily contributions within 2.4011e−10 yuan and cumulative paired contributions within 3.3197e−10.

These are `SCENARIO_CONDITIONAL_NOT_CERTIFIED`, not historical fair-value or execution-price certification. The third-party 0.11 announcement was public May 20; hindsight and time-constrained assumptions remain distinct. The bounded state contract covers only 000540.SZ on May 22–June 14 for `EXECUTION_STATE`, not global ST enum interpretation or valuation permission. Reproduce with `tools/research/run_p9_s01.py`, frozen original inputs, S01B `state-contract.json` and the bound suspension notice; use a fresh output and `tools/research/publish_p9_s01b.py` for original comparisons. TODO: reassess the June 15 event boundary and acquire rights-registration/payment evidence before extending the scenario.

## P14-03: restored research supply, not restored frozen results

The 2026-11-30 recovery investigation located the P11-05 executed freeze contract at snapshot `433cd82`, but did not recover its original normalized inputs or raw request archive from the inspected local roots and historical archive inventories. The current preparation configuration is not the executed input identity. The D-drive archive alias and `T:/FactorLab-archives` refer to the same storage, not independent backups.

New public Binance USD-M observations are available through an external versioned research store. The initial two-asset slice covers 2025-01-01 through 2025-02-02 exclusive; the subsequent 30-symbol collection requests 2022-11-01 through 2026-11-01 exclusive. Its 918 attempts comprise 917 HTTP 200 responses and one FTM kline transport failure; partial FTM observations and shorter listing/exit histories remain explicit, not synthesized into complete coverage. The [asset inventory](https://github.com/Wind-Maker1001/FactorLab/blob/32ec677f6ae02249ab8a3a2ae6121451b9a33d6b/docs/data/DATA_ASSET_INVENTORY.md) identifies exact versions and the [workflow](../RESEARCH_WORKFLOW.md#real-hourly-data-and-shared-market-features) gives incremental and shared-factor entry points.

These are newly acquired dataset identities, not byte-identical P11 restoration or new independent OOS. Acquisition time, close time and observed funding settlement time retain separate meanings. Present exchange status/rules do not certify historical listing, delisting, execution rules or PIT availability. Cache equality preserves an input-dependent calculation; it does not upgrade the financial qualification of that input. Future labels, fitted training directions and account-state decisions remain outside the shared market-feature cache.

TODO: recover the original P11 input identities and missing historical availability/rule evidence before claiming original-load replication or broader financial admission. New-version real-data performance measurements must remain separately identified.

## Provenance and recovery

Source snapshot: `433cd82`. Original repository paths: `docs/validation/p11-03/REPORT.md`, `docs/validation/p11-05/REPORT.md`, `docs/validation/p10-04/FINANCIAL.md`, `docs/validation/p10-d01/REPORT.md`, `docs/validation/p10-d02/REPORT.md`, `docs/validation/dq-01/REPORT.md`, `docs/validation/dq-02/REPORT.md`, `docs/validation/dq-02b/REPORT.md`, `docs/validation/dq-03/REPORT.md`, `docs/validation/dq-c01/REPORT.md`, `docs/validation/p9-s01/REPORT.md`, `docs/validation/p9-s01b/REPORT.md`, `docs/validation/p9-s02/REPORT.md`. Frozen definitions, input manifests, private-source identities and full account tables remain identified by those study directories. Recover original Markdown through [history recovery](../validation/history/README.md) and filter [INDEX.csv](../validation/history/P13-04-INDEX.csv) by original path. Git recovery: `git show 433cd82:<original-path>`. Restored inputs must retain their original path/configuration identities; new outputs belong under `results/`.
