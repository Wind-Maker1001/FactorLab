# Monte Carlo financial evidence

## What simulation establishes

Conditional sampling precision is not model adequacy, prospective validation or profitability. Preserve model, calibration period, frozen configuration, horizon, seed protocol, batch/chunk layout and backend with each estimate. CPU and CUDA do not share an identical random stream merely because their seeds agree. Paired economic comparisons consume the same frozen price matrix; Paper/FIFO audits consume the same rounded prices as the batch kernel.

## MC-02: precision versus calibration risk

The bounded 70-cell run took 76.817 seconds. At 10,000 paths, CVaR95 across-seed standard deviation was 0.096 percentage points for GBM and 0.103 for moving-block bootstrap, versus 2.922/1.941 at 16 paths; interval widths were 0.470/0.522 pp. Changing calibration from 1,440 to 2,159 returns moved means 1.610/1.539 pp. More samples reduced simulation error without removing calibration risk. A snapshot obtained after the historical period did not establish a prospective realized-OOS comparison.

## MC-05-F06: 24 million independent Grid accounts

Frozen inputs: `configs/mc05_grid_tail.json`, `configs/research/mc05_f06.json`; initial equity 1,000 USDT, 4 bp fees, 6 bp slippage, synthetic capacity 0.10, no funding, TTL 100 hours without renewal. Inventory survives expiry. Four models × five seeds × one million accounts at 168 hours produced 20 million accounts; each 720-/2160-hour study added two million (100,000 per model/seed). All 24 million were unique, zero rejected. There were 360 Paper/FIFO audits, including 120 independently random selections.

| Horizon (h) | Model | Five-seed mean return (%) | CVaR99 loss (%) |
|---|---|---:|---:|
|168|GBM|−0.003802|0.414632|
|168|MBB|−0.005336|0.412936|
|168|Regime|+0.010162|0.325701|
|168|Jump|−0.354367|2.620726|
|720|GBM|−0.012143|0.865795|
|720|MBB|−0.016896|0.846075|
|720|Regime|+0.066690|0.468886|
|720|Jump|−1.193159|4.506327|
|2160|GBM|−0.033033|1.395486|
|2160|MBB|−0.047320|1.379779|
|2160|Regime|+0.234370|0.476659|
|2160|Jump|−1.645490|5.371614|

At 168h zero-fill proportions were 38.793500% GBM, 46.004160% MBB, 57.577400% Regime and 21.382460% Jump. Low activity is part of the estimand, not evidence of trading skill. CVaR99 interval widths from 10,000 to one million paths narrowed GBM 0.049545→0.005128 pp, MBB 0.059080→0.005991, Regime 0.060142→0.006054, Jump 0.202749→0.020548. Model disagreement remained. Jump's hourly probability 1/168 and 30% downward shock are declared stress assumptions, not empirically certified forecasts.

Reproduce with `tools/research/run_mc05_f06.py` and `tools/research/report_mc05_f06.py`, using the frozen definitions and original native seed/chunk protocol. Do not claim exact replay through the older seed-plus-batch-id scheme. Original raw archives: `T:/FactorLab-mc05-f06/archives/formal-168.zip`, `formal-720-t.zip`, `formal-2160.zip`.

## Parameter selection and execution-clock negatives

MC-GRID-OPT-01 evaluated stage A's 55 configurations, stage B's 500 +2 baselines, and stages C/D's 20 +2, across four models / five seeds / 100,000 paths, with 352 historical evaluations and 166 Paper/FIFO audits. **Zero research-profitability candidates** passed the frozen multiplicity-corrected cross-model rule. Stage-D means ranged GBM −0.04732% to zero, MBB −0.03963% to zero, Regime zero to +0.04427%, Jump −0.80276% to zero. The experiment does not supply conservative/balanced/high-risk profitable allocations. Reproduce `configs/research/mc_grid_opt_01.json` with the frozen stages of `tools/research/run_grid_parameter_study.py`; see [frozen-path scans](frozen-path-parameter-scans.md).

MC-05-F04A showed TTL extensions can increase participation while worsening return/drawdown; there is no universal preferred TTL. F04C hourly/minute replay both ended at NAV 1,000 with no fills, so that pair cannot estimate a meaningful clock effect. In F04C-02's first independent week, hourly NAV was 998.96498519904 and minute NAV 998.5535741004 (−0.41141109864 USDT difference), both two fills and no realized cycles. In the second independent week [2026-05-22, 2026-05-29), each clock had one 0.1-unit fill: hourly NAV 999.85444582824, minute NAV 999.86645783112 (difference +0.01201200288 USDT); minute holding duration increased 5.6h. The third week [2026-05-29, 2026-06-05) had zero fills and NAV 1,000 for both. None of these weeks established realized cycle alpha. The clock comparison holds hourly synthetic capacity 0.10 fixed and leaves reverse-order generation at the hourly decision stage: it isolates quote-observation timing, not measured real-market depth or minute-frequency strategy decisions.

## Interpretation and reproduction boundaries

Use linear-quantile VaR and fractional worst-tail-mass CVaR; display loss sign, mass and uncertainty method. Regime blocks preserve the explicitly fitted state-conditioned construction; jump overlays are stress scenarios. USD-M risk overlays require funding schedules, actual settlement marks and an explicit maintenance-margin/liquidation rule source if those phenomena are modeled. Full entry-notional collateral alone is not liquidation simulation. Missing funding is not zero funding, and current exchange snapshots do not certify historical rules.

The optimized CPU/CUDA Grid transition kernel is independently checked against GridExecution/PaperBroker/PaperStore, not a replacement for authoritative execution. Signed funding is `−quantity × settlement_mark × rate`, rounded per event to 1e−8 USDT ties-to-even and applied before current-observation fills. Funding outside the accepted account domain is rejected, not repaired or silently pooled into accepted summaries. Funding, fees and execution-price slippage remain separate; embedded slippage is not deducted twice. [Synthetic execution](grid_synthetic.md) describes support boundaries; [Monte Carlo usage](monte_carlo.md) describes estimands and execution.

## Provenance and recovery

Source snapshot `433cd82`; original research paths under `docs/research/`: `mc-tail-reliability.md`, `mc-regime-jump.md`, `mc-perp-risk.md`, `mc-grid-tail-convergence.md`, `mc-05-f06.md`, `mc-grid-gpu-01.md`, `mc-grid-gpu-02.md`, `mc-grid-opt-01.md`, `p7-r10-grid-monte-carlo.md`. Original financial reports: `docs/validation/mc-02/REPORT.md`, `docs/validation/mc-05-f03/FINANCIAL.md`, `docs/validation/mc-05-f04a/FINANCIAL.md`, `docs/validation/mc-05-f04c/FINANCIAL.md`, `docs/validation/mc-05-f04c-02/FINANCIAL.md`, `docs/validation/mc-05-f06/REPORT.md`. Use [history recovery](../validation/history/README.md) and [INDEX.csv](../validation/history/P13-04-INDEX.csv) original-path lookup for the full reports, frozen input identities and reproduction receipts, or `git show 433cd82:<original-path>` for original Markdown. New results belong under `results/`, with immutable ExperimentTracker identities.
