# P15-R01: funding carry mechanisms and prospective observation

## Financial question

Does the fixed `negative_funding_sum_168` portfolio earn persistent, executable compensation from funding and subsequent relative prices? Its selection for further study followed disclosure of attractive P14-04 control results. All original history is therefore reused evidence, not a fresh test. The prospective main strategy inherits the original configuration and implementation without parameter tuning.

## Independent reconstruction of original captures

The original account captures were reconstructed using a signed inventory ledger independent of PaperBroker. Funding precedes same-time fills. Reversals split closing and opening quantities and allocate fees and execution shortfall to their economic sides. Both actual and reference entry prices follow the executed quantities; reference-price accounting is not a counterfactual unconstrained portfolio.

| Original cost case | Reference-price P&L | Execution shortfall | Actual-price P&L | Signed funding | Fees | Net P&L, USDT |
|---|---:|---:|---:|---:|---:|---:|
| Base | 4091.424411 | 441.412470 | 3650.011941 | 942.627684 | 613.916882 | 3978.722742 |
| Double cost | 3977.199756 | 783.820723 | 3193.379033 | 906.136976 | 1174.977182 | 2924.538826 |
| Execution stress | 3545.967349 | 767.842306 | 2778.125043 | 874.124048 | 1150.522993 | 2501.726098 |

Each row reconciles to final equity minus 10000 USDT within 1e-6 USDT. Independent cash, funding, collateral and FIFO audits pass for these original captures. This table is a new attribution of retained execution evidence. A subsequent base-cost replay of the original pinned NPZ targets independently reproduced net return 39.78722742194236%, fees 613.9168824015 USDT and funding 942.6276835957366 USDT, with a passing independent account audit.

Independent 10000-USDT single-side accounts, using the original signed target sleeves without rescaling, returned +9.518876780362051% for the 0.4 low-funding long sleeve and +17.069700951158717% for the 0.4 high-funding short sleeve. Funding was respectively +496.0776925497068 and +299.15392539937204 USDT; fees were 198.9283895135 and 353.8639532835 USDT. Both liquidated and passed independent audits. Their sum is not the shared-account return: independent compounding and collateral paths differ. These returns do not establish exposure-matched incremental alpha.

Within the original shared base account, the long side generated 1075.141597 USDT actual-price profit and 621.748139 USDT funding, less 249.004166 USDT fees, for 1447.885570 USDT net. The short side generated 2574.870344 USDT actual-price profit and 320.879544 USDT funding, less 364.912716 USDT fees, for 2530.837172 USDT net. Short-side price gains are the largest component; the portfolio is not merely a long-side carry collection strategy.

The accounting identities are:

- Actual-price P&L + signed funding − fees = net P&L.
- Reference-price P&L − execution shortfall = actual-price P&L.

Slippage is embedded in actual fills and must not be subtracted again from actual-price P&L or reported NAV. The base strategy's price component is about 3.87 times its direct funding income. Thus the historical return cannot be described as simply collecting funding. Whether relative price movements reflect reversal, persistent trends, crowding or compensation for asset-specific tail risk requires the separate mechanism analysis; the accounting identity does not identify a causal mechanism.

## Side risk and realized account exposure

All nine newly replayed paths—three portfolio identities under three original cost cases—completed, liquidated and passed independent accounting audits. The original strategy reproduced +39.787227% base, +29.245388% double cost and +25.017261% execution stress.

| Base account | Net return | Sharpe | Maximum drawdown | Daily VaR95 loss | Daily CVaR95 loss |
|---|---:|---:|---:|---:|---:|
| Low-funding long, gross target 0.4 | 9.52% | 0.36 | 24.78% | 1.86% | 2.77% |
| High-funding short, gross target 0.4 | 17.07% | 0.53 | 24.46% | 2.17% | 3.03% |
| Original long–short, gross target 0.8 | 39.79% | 1.46 | 5.96% | 1.01% | 1.45% |

The standalone sleeves bear substantial directional and tail risk even at half the combined target gross. Their worst daily returns were −8.20% long and −4.55% short, versus −2.55% combined. Under execution stress the independent short sleeve returned only +1.09% and lost 6.88% on its worst day. Favorable combined historical drawdown does not remove short-squeeze or single-asset jump risk.

Actual mean gross exposure for the original account was 0.78418, mean signed net 0.00410, and maximum daily gross 0.91326. The 0.8 target is not a hard bound on drifted realized gross. Executed reference notional was 122.78 times initial capital. XLM had the largest absolute cumulative contribution, 8.66% of the sum of absolute asset contributions; this denominator is not net profit. These account-risk statistics do not certify larger capital capacity.

## Historical mechanism evidence

The prewritten descriptive family contains 288 tests spanning all three original windows, four contemporaneously known breadth states, three associations and eight endpoints. It retains empty or insufficient-coverage cells, uses HAC-20 and 2000 moving-block bootstrap samples with 20-day blocks, and applies Holm across the entire family. Observations are daily cross sections, not independently pooled asset-days. Quantile ties are never split.

| Association | Research | Validation | Test |
|---|---:|---:|---:|
| Latest funding versus funding 24h later, mean RankIC | 0.424 | 0.339 | 0.299 |
| Past 168h funding versus future 72h funding, mean RankIC | 0.551 | 0.520 | 0.492 |
| Future funding high-minus-low spread, basis points | 11.38 | 6.99 | 10.97 |
| Past funding versus future price, mean RankIC | -0.040 | -0.074 | -0.014 |
| Future price high-minus-low quantile spread | +0.165% | -1.015% | -0.485% |

Funding persistence survives correction in all windows. The negative funding–future-price association survives in validation, not in research or test. Thus the evidence supports persistence of funding differences more strongly than a universal future-price reversal explanation. Funding spreads in this table are observed rate sums, not mark-weighted account cash flows.

High-funding assets also tend to have higher trailing market beta. In the test window the low-funding quantile has mean lagged beta around 0.91–0.97 across market states, versus 0.99–1.05 for high funding. Dollar neutrality therefore need not imply beta neutrality. Neither this exposure difference nor price associations identify whether crowding, compensation for jumps, or another common cause generated the historical price profit.

## Beta, benchmarks and capacity

The fixed historical beta-neutral control returned 45.32%, with 14.37% annualized volatility and 5.61% daily-mark drawdown, versus 39.79%, 16.38% and 5.96% for the original account. Its paired improvement did not survive the predeclared 31-test Holm family; none of that family's tests passed 5%. Estimated target-beta neutrality is not realized neutrality: account beta was approximately 0.024 against equal weight and 0.020 against inverse volatility.

Original targets replayed at 100000 USDT returned 43.13%; at 1000000 USDT they returned 20.32%. Million-USDT mean gross fell to 0.750, versus 0.784 at 10000 USDT. These nonlinear execution results do not support linear scaling of the original return. Dynamic equal weight returned −40.81% with 45.75% volatility and 57.19% drawdown; inverse volatility returned −33.42% with 42.04% volatility and 53.34% drawdown. Their directional risk differs substantially from the carry account, so raw outperformance is not exposure-matched alpha.

## Prospective contract and current state

`configs/research/p15_r01_funding_carry.json` specifies the original configuration identity, independent account identity, comparison set, inference and candidate gates. The independent return sample starts only at the first executable decision after immutable protocol freeze and account activation. Previously observed November data and warmup inputs do not count as prospective returns.

The primary family contains three one-sided mean-return tests: net daily return and excess daily return over each existing dynamic allocation benchmark. HAC uses 20 lags; uncertainty also uses 2000 moving-block bootstrap replications with 20-day blocks. Holm adjustment retains all three tests. At least 120 genuinely new complete observation days, positive net and relative returns and corrected significance are necessary for candidate consideration; risk, execution and cost robustness are assessed separately. No automatic deployment follows.

The independent Shadow instance is reserved as `p15-r01-funding-carry-shadow-v1`. The initial incremental warmup collection stopped on a list/tuple coverage-merge sorting error before publishing a new data version. The collector now sorts intervals by their endpoints; the data-version and attribution tests pass. The resumed collection published append version `975f19376aaee64f97cc65b600a96c1c76692217836015e7314c9b37aac04286`, parent `be05950d3c545b451d421ef536074dd787ffea4278248d63b875542b335dde62`, requesting [2026-11-02, 2026-11-30) UTC. This is warmup, not independent prospective return evidence. The final implementation contract superseded earlier pre-observation engineering freezes without changing strategy parameters. The dedicated experiment was activated at the host-recorded UTC time **2026-11-30 17:19:48.246638**, with 10000 USDT cash and no positions. Its first decision boundary is the completed 2026-11-30 23:00 UTC bar, with the return observation starting at **2026-12-01 00:00 UTC**. Actual fills remain subject to the unchanged original engine's prior-bar volume allowance; an initial boundary does not guarantee a fill. The activation receipt binds the initial immutable data version and per-asset observed endpoints. Complete fresh return days remain **0**; the receipt state is `ACTIVATED_AWAITING_FIRST_EXECUTABLE_DECISION`. Continuous observation reconstructs the same fixed-inception account using the original engine with terminal liquidation disabled. Previously observed input prefixes remain immutable across extensions, including funding settled at the cutoff. The two dynamic benchmark accounts follow the same non-liquidating observation boundaries. The current official Demo adapter rejects signed short targets; changing the strategy to long-only would not validate funding carry.

## Commands

Freeze to a new external directory before new outcome evaluation:

```sh
python -I tools/research/run_funding_carry.py freeze --config configs/research/p15_r01_funding_carry.json --output '<NEW_PROTOCOL_DIRECTORY>'
```

Reconstruct original retained captures, supplying private local bindings:

```sh
python -I tools/research/run_funding_carry.py attribute --study '<ORIGINAL_STUDY>' --base '<BASE_BATCH>' --double-cost '<DOUBLE_BATCH>' --execution-stress '<STRESS_BATCH>' --output '<NEW_ATTRIBUTION_DIRECTORY>'
```

Continue the activated experiment with a completed-hour cutoff and a newly acquired immutable version:

```sh
python -I tools/research/run_funding_carry.py observe --protocol '<ACTIVATED_PROTOCOL_DIRECTORY>' --version '<NEW_DATA_VERSION>' --end '<COMPLETED_UTC_HOUR_AFTER_START>' --output '<NEW_OBSERVATION_DIRECTORY>'
python -I tools/research/analyze_funding_carry.py --help
```

Observation updates reconstruct the same account from its fixed start without terminal liquidation. Each output binds its input data version, activation receipt and previous observation hash. With `--previous '<PRIOR_OBSERVATION_DIRECTORY>'`, previously observed bar prefixes and funding settlements at or before the preceding cutoff remain fixed; only the unseen suffix is appended. The `tick` entry selects the prior observation automatically.

```sh
python -I tools/research/run_funding_carry.py tick --protocol '<ACTIVATED_PROTOCOL_DIRECTORY>'
```

The first real tick completed at **2026-11-30 17:10:15.664884 UTC**, acquiring current completed observations into version `0a041eabe38c319bec10febea04ece72a3c658279df9840bb493a02a93b221ee`. Its waiting receipt explicitly reports zero complete fresh return days and zero positions. No synthetic return was added.

The isolated Windows Task Scheduler job `FactorLab-P15-R01-Funding-Carry` is registered to run daily at **00:17 UTC** (08:17 host local time), using the existing collector and research engine. It ignores overlapping invocations and starts missed runs when the host becomes available. There is no order connection to an official Demo or real-money account. Historical beta-neutral, capacity and benchmark-relative uncertainty evidence is included above. Financial persistence remains undetermined. Each completed observation also emits `evaluation.json`, excluding the unfinished UTC day and retaining all three primary hypotheses when inference is unavailable.
