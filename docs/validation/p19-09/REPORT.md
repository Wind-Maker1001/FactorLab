# P19-09 Strategy stress and execution fragility

## Research design

Thin research-only adapters rerun the existing independent signal, Grid/Paper and
signed Funding Carry executors. They do not introduce an execution engine, public
entry registration, service or production workload. The implementation base is
`20472893ad236c88bce02388889b0f9f94c73cf6`.

The frozen strategies are v179, `p8_r10_strategy_a_fixed.json`, and
`negative_funding_sum_168` from the P14-04 frozen account contract. Funding Carry
here is the existing signed cross-sectional futures strategy, not an invented
Spot/perpetual hedge. All evidence is **historical reuse, not fresh OOS**. No
strategy parameter was selected again from Test or stress results.

The primary batch declared baseline plus 13 stresses before replay. A second
batch declared funding reversal, indicator error and six capability probes before
its replay. Its three repeated baselines match the first batch exactly. The
combined evidence contains **66 unique runs: 40 completed, 26 explicitly
unsupported, zero failed and zero default account exits**. Three earlier failed
pilot receipts remain in `evidence.json`: two invalid Grid volume inputs and one
Funding receipt-calendar mismatch. Those integration defects were corrected,
without deleting failed outcomes or losing strategies.

Each component declares units, assets, bounds and ordered application. Fees,
slippage, delay, capacity and fill controls go to native executors. Market stress
changes inputs before rebuilding frozen signals and replaying accounts. OHLC
prices share a positive scale within each candle; jumps persist, volatility scales
joint historical log returns and news shares one addressed Gaussian event across
assets. Liquidity scales observed base volume. Grid volume is floored to whole
base units, following the existing R10 loader. Funding marks follow the declared
price scale; funding rate changes rebuild carry signals and settle through the
native ledger. No arbitrary terminal-return haircut is used.

## Support and reuse boundaries

| Mechanism | Signal v179 | Grid | Signed Funding Carry |
|---|---|---|---|
| Fees / slippage | Native replay | Native Paper replay | Native replay |
| Additional delay | Daily bars | Unsupported: no native delay control | Hourly bars |
| Capacity | Native observed-volume ratio | Native participation | Previous-bar participation |
| Partial fill factor | Native deterministic factor | Unsupported: no exposed factor | Deterministic capacity factor, not probability |
| Liquidity / jump / volatility / news | Rebuild strategy and replay | Frozen config and replay | Rebuild strategy and replay; linked funding mark |
| Funding increase / sign reversal | Unsupported account | Unsupported adapter; funding not simulated | Native signed settlement and signal rebuild |
| Causal indicator noise | Frozen provider exposes no mapping | Unsupported | Existing 168-hour score, addressed multiplicative noise |
| Lookback / threshold / parameter mapping | Frozen provider exposes no mapping | Unsupported | Frozen factory exposes no mapping |
| Market-impact model | No exposed native model in these adapters | Unsupported | Unsupported |
| Basis / collateral / exchange liquidation | No declared financial contract | No declared financial contract | No declared Spot/Index/Mark contract or exchange liquidation model |

The scenario schema can describe unsupported requests; validation returns reasons,
not fabricated financial capability. `evaluation/execution_risk.py` remains the
native A-share diagnostic machinery, not a substitute account for these engines.
`prediction/stress/` handles finite-claim cashflows, not bar replay. The existing
`perp_risk` overlay is read-only risk evaluation, not exchange liquidation, and
must not rebook settled funding. `regime_jump` and Monte Carlo close paths do not
supply observed OHLCV, liquidity or funding dependencies. Existing
`grid_funding`, inventory-risk and `p9_fee_sensitivity` saved-fill overlays cannot
replace counterfactual execution replay. Parameter-inference, permutation and
Monte Carlo studies remain separate estimands rather than being relabeled as
execution stress. This implementation adds no second version of those models.

## Historical results

Return, drawdown and CVaR are percentages; costs are native account currency.
CVaR is the loss-positive daily 95% expected shortfall with fractional boundary
mass. Turnover in the evidence uses executed notional divided by preceding daily
NAV; native summary turnover retains its own definition.

| Strategy / scenario | Return | Sharpe | Sortino | Max DD | CVaR |
|---|---:|---:|---:|---:|---:|
| v179 baseline | 186.9814 | 1.7779 | 2.8250 | 15.2525 | 2.1581 |
| v179 fees 2x | 171.6742 | 1.6898 | 2.6741 | 15.7575 | 2.1631 |
| v179 jump -0.1 log | 159.2027 | 1.5570 | 2.3300 | 22.7271 | 2.3239 |
| v179 joint execution | 144.5100 | 1.5183 | 2.3489 | 15.2993 | 2.1914 |
| Grid baseline | -36.4013 | -1.8612 | -2.2515 | 41.9542 | 5.9775 |
| Grid volatility 1.5x | -47.9568 | -2.0160 | -2.3861 | 55.2313 | 8.0478 |
| Grid slippage 10 bps | 0.0000 | undefined | undefined | 0.0000 | 0.0000 |
| Carry baseline | 39.7872 | 1.4577 | 2.8178 | 5.9625 | 1.4476 |
| Carry fees 2x | 33.2598 | 1.2582 | 2.4071 | 6.3197 | 1.4644 |
| Carry participation 0.00001 | -7.3242 | -0.3569 | -0.5615 | 19.9422 | 1.3285 |
| Carry joint execution | -11.5035 | -0.6018 | -0.9442 | 21.7049 | 1.3392 |
| Carry funding reversal | -30.3283 | -1.4176 | -1.6472 | 33.5515 | 2.3360 |
| Carry indicator noise | 44.1702 | 1.5860 | 3.0766 | 6.0185 | 1.4507 |

The full set, including profitable stress outcomes, is retained in
[`evidence.json`](evidence.json). Partial fills improve v179's historical terminal
return in this sample; that outcome is retained, not forced into a monotonic
stress narrative.

**v179 is cost- and downside-gap-sensitive.** Doubling fees reduces return by
15.3072 percentage points while retaining 873 fills. Its booked costs rise from
29,726.53 to 57,544.47 USD. Ten-bps slippage books 28,772.22 USD of slippage in
addition to fees, for 57,543.87 USD total. The synchronized downward jump increases
drawdown by 7.4746 points. Joint execution reduces return by 42.4714 points; actual
costs are 58,320.99 USD, not a posthoc subtraction from baseline returns.

**Grid is dominated by inventory and lifecycle, not the sampled fee range.** Its
baseline has one fill, one risk trigger, final state `PAUSED`, and residual
inventory 0.04. Fees 4x change return only from -36.4013% to -36.4829%. The
volatility stress increases drawdown to 55.2313%. Ten-bps slippage prevents the
only fill, leaving cash and zero return; this discontinuity is not evidence that
higher costs improve the strategy. Reduced capacity and half liquidity do not
bind that particular order. No terminal liquidation is invented to hide residual
inventory or the paused lifecycle.

**Carry is fragile to execution capacity and funding regime.** Participation
0.00001 cuts normalized turnover from 98.1226 to 34.7570 and turns +39.7872% into
-7.3242%. Joint execution ends at -11.5035%, despite lower total booked costs
(707.59 versus 1,055.33 USDT), showing that exposure/path changes dominate direct
friction. Funding reversal ends at -30.3283%, with one native risk trigger and
three forced reductions totaling 132.72 USDT. The news scenario ends near baseline
return but has one trigger and ten risk exits totaling 559.14 USDT; terminal
return alone misses that operational fragility.

Carry baseline fees are 613.9169 USDT, slippage 441.4125 USDT and settled funding
+942.6277 USDT. Final cash and equity are 13,978.7227 USDT with no residual
positions and `paid_orderly_exit`. Attribution records booked fee, slippage and
funding deltas plus an algebraic exposure/price residual. These are not additive
causal contributions of individual stress components. Fill rates retain explicit
native definitions: orders with any fill for v179/Grid, filled versus rejected
execution attempts for Carry; they are not quantity fill fractions.

## Paired uncertainty and break-even costs

Daily histories contain 977 signal slots, 193 Grid slots and 542 Carry slots.
P19-03 stationary bootstrap resamples aligned baseline/candidate rows with mean
block length 20, 199 replicates and seed 1909. Historical days, not simulated
paths, are inference observations. Each logical path is analyzed separately.
The primary test is two-sided HAC mean daily return difference; Holm uses the
full **63-comparison** combined family, including unavailable capabilities.
No family is reduced to successful or significant scenarios.

Selected terminal-return-difference 95% stationary intervals, in percentage points:

| Comparison | Point delta | Interval |
|---|---:|---:|
| v179 fees 2x | -15.3072 | [-33.6265, -7.9350] |
| v179 joint execution | -42.4714 | [-151.1149, 8.2176] |
| Carry fees 2x | -6.5274 | [-10.2194, -4.9439] |
| Carry capacity | -47.1115 | [-106.4068, -18.5283] |
| Carry joint execution | -51.2907 | [-104.7958, -17.2928] |

Only fees 2x/4x and slippage for v179 and Carry reject the primary null after
combined-family Holm adjustment. The nonlinear terminal-return intervals are not
the same hypothesis as HAC mean daily differences. Wide or undefined intervals
and zero-variance Grid comparisons remain visible. The supplemental scenarios
were declared after the primary batch, so their results are exploratory rather
than retroactively part of its original declaration.

At sampled fee multipliers 1, 2 and 4, v179 and Carry remain profitable; Grid is
already unprofitable throughout. **No break-even fee is identified within the
sampled [1, 4] range for any account.** No interpolation, extrapolation, monotonic
root assumption or Test-guided cost search is performed.

## Financial equivalence and reproducibility

The zero-stress validator compares actual historical native outputs exactly:

- Signal: daily NAV, fills, orders, targets and summary.
- Grid: daily account, execution ledger and complete native result.
- Carry: rebuilt signal targets exactly equal the original frozen target parquet;
  native daily account, fills, order/audit lists, terminal state and summary match
  a direct replay of those original targets.

v179 baseline PnL/NAV residual is 6.985e-10 USD, with positive cash and zero
borrowing. Funding/fee/position accounting is inherited from the same native
account, not reconstructed in a substitute simulator. Terminal midnight receipts
retain original timestamps while their evaluation date follows the last NAV that
already includes their cashflows.

**83 tests passed** on Python 3.14.0, covering added stress tests and existing
multi-mechanism execution, Grid execution and robustness regressions. Native
execution tests cover future-data perturbation before delayed fills, previous-bar
volume bounds, signed long/short positive/negative funding cash conservation,
Decimal fee multipliers, common standalone/joint random events and persistent
jumps. An actual native random replay produces equal financial metrics in serial,
spawn multiprocessing and path shards. RNG addresses seed/path/event, excluding
scenario names, worker identities and shard sizes.

Both historical batches use two spawn workers with single-thread BLAS. Admission
is 768 MiB parent plus two 1,536 MiB worker estimates within 4,096 MiB; it is not
an OS-enforced memory cap. Measured process-tree peaks are 1,625.86 MiB and
1,558.38 MiB. Wall times are 374.25 s and 90.08 s; process-tree CPU times are
756.72 s and 146.73 s. Resource sampling interval is 0.1 s.

## Reproduction

Run with the repository's supported Python environment and locally bound frozen
inputs; the campaign verifies Funding input identities against its existing
contract. The supplementary receipt records portable signal/Grid input hashes.

```sh
python -m pytest tests/research/test_strategy_stress_*.py \
  tests/research/test_multi_mechanism_execution.py \
  tests/research/test_grid_execution.py tests/research/test_strategy_robustness.py -q
python -I tools/research/validate_strategy_stress.py \
  --output <new-output> --signal-inputs <definition-and-market-directory> \
  --grid-bars <frozen-grid-parquet> --funding-data <frozen-main-panel> \
  --terminal-funding <frozen-terminal-panel>
python -I tools/research/validate_strategy_stress_equivalence.py \
  --signal-inputs <definition-and-market-directory> --grid-bars <frozen-grid-parquet> \
  --funding-data <frozen-main-panel> --terminal-funding <frozen-terminal-panel> \
  --frozen-targets <negative_funding_sum_168.parquet> --output <equivalence.json>
```

The checked-in recipe contains the union of both historical batches. Running it
now produces one full-family study. `summarize_strategy_stress.py` combines
retained batch receipts, checks repeated baselines, recomputes normalized execution
metrics from saved fills/NAV and applies the combined-family Holm correction.
