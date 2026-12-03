# P19-01 — Overfitting and selection-bias diagnostics

## Scope and integration

The pure statistical module, typed search-evidence adapter and historical example are implemented. Numerical differential, historical runs and artifact regeneration have completed. The final numerical, search-evidence, existing statistics/evaluation and report regression suite passed **150 tests in 35.50 s**, with no failures or skips (see `regression.xml`).

These are offline retrospective diagnostics, not new admission or deployment conditions. Chronological walk-forward validation, production execution and frozen research results are unchanged. No scheduler, CLI or ExperimentTracker registration is added.

### Reused machinery

- `metrics/risk.py::sharpe_ratio`: sample-standard-deviation Sharpe and effective annual risk-free-rate conversion.
- `metrics/robustness.py::holm_adjust`: declared-family Holm adjustment, including unavailable members. Existing HAC/block bootstrap remain mean-inference machinery; they are not substituted for Sharpe uncertainty.
- `evaluation/research.py`: `ResearchEvaluation`, `EvaluationResult`, `EvaluationContext`, `MetricValue`, JSON tables and return-content receipts. The new explicit `overfitting` entry point does not alter existing metrics.
- `research/external_validation/financial.py::deflated_sharpe_ratio`: historical study approximation remains unchanged, including its 252-day convention and assumed null Sharpe variance. The new module makes trial variance explicit instead.

No existing BH/BHY correction or CSCV machinery was found. The `bh` in `research/multi_mechanism_bh.py` means buy-and-hold. No additional library dependency is introduced; calculations use existing NumPy/SciPy. The optional measurement tool uses psutil, already used by project benchmark environments.

## Mathematical definitions

Let \(T\) be observations, \(f\) periods/year, \(r_f\) the effective annual risk-free rate, and \(x_t=r_t-[(1+r_f)^{1/f}-1]\). Sharpe \(s=\bar{x}/\operatorname{std}_{ddof=1}(x)\) is per observation; annualized Sharpe is \(s\sqrt f\). Central moments use \(m_j=T^{-1}\sum(x_t-\bar{x})^j\), skew \(g_3=m_3/m_2^{3/2}\), and Pearson kurtosis \(g_4=m_4/m_2^2\), not excess kurtosis.

Define \(A=1-g_3s+(g_4-1)s^2/4\).

1. **PSR:** \(\Phi((s-s_*)\sqrt{T-1}/\sqrt A)\). The public summary-based API supports published numerical cases without fabricating a return path matching prescribed moments.
2. **DSR:** PSR at \(s_0=\sqrt{v_s}a_N\), where \(v_s\) is explicitly supplied across-trial Sharpe variance and \(a_N=(1-\gamma)\Phi^{-1}(1-1/N)+\gamma\Phi^{-1}(1-1/(Ne))\). The adapter estimates \(v_s\) from complete same-window candidate Sharpes. This is not an estimate of unobserved historical trials. A single trial has zero selection benchmark. Fractional trial-count interpolation close to one can fall outside the expected-maximum approximation's domain; it is reported unavailable, not clamped.
3. **MinTRL:** \(1+A[\Phi^{-1}(p)/(s-s_*)]^2\), a continuous observation-count requirement for \(p>0.5\). Nonpositive Sharpe gap is unreachable. It is not rounded to an integer and is not a promise that a future estimate will retain today's moments.
4. **MinBTL:** \((a_N/s_*)^2\), in observations for a positive per-observation target. This is Theorem 3.1, equation (3.2), of Bailey et al. (2014). The Gaussian bound \(2\log N/s_*^2\) is larger and is reported only as a comparison, not mislabeled as the approximation. Neither quantity is MinTRL or a confidence guarantee. For one trial the selection-only requirement is zero.
5. **CSCV/PBO:** partition the complete calendar into \(S\) contiguous blocks (`array_split`; all rows retained if uneven); enumerate all \(\binom S{S/2}\) IS subsets and their complements. Select every IS-best tie with equal weight. OOS ascending average rank \(r\) gives \(\lambda=\log[r/(N+1-r)]\). PBO is the mean within-split fraction with \(\lambda\le0\). All-identical candidates therefore yield PBO=1 under this tie/median convention; that is an uninformative ranking, not evidence of certain future failure. A degenerate split makes the full-family PBO unavailable, rather than disappearing from the denominator.
6. **Single-statistic Sharpe Haircut:** \(z=|s|\sqrt T\), \(p_0=2\Phi(-z)\), adjusted by \(N\) (Bonferroni) or \(NH_N\) (BHY rank-one bound). Invert the two-sided normal tail to a signed adjusted Sharpe. Negative Sharpe keeps its sign; the haircut reduces magnitude, not economic loss. Log-tail inversion remains stable when ordinary tail probabilities underflow. Zero Sharpe and one trial have zero haircut.
7. **Family BH/BHY:** for ordered p-values, reverse cumulative minima of \(mp_{(i)}/i\) or \(mH_mp_{(i)}/i\), clipped to one. Unavailable entries remain unavailable and do not reduce \(m\). Full-family BHY haircut uses the family-adjusted two-sided p-value. These normal-test adjustments are **not the complete Harvey–Liu simulation procedure**. They are distinct from PSR/DSR probabilities.

### Search and numerical semantics

`SearchEvidence` preserves candidate identity, selectable status, failure/unfinished/uncompared reasons, scope, net-return/cost definition, window role and source receipts. Actual trials count attempted selectable records, not Monte Carlo paths, WFO windows, endpoints, controls or replay scenarios. It is not inferred as windows × parameter count.

DSR's primary scenario uses the declared actual search count. Correlation-spectrum participation rank \((\mathrm{tr}C)^2/\mathrm{tr}(C^2)\) is a separately labeled heuristic sensitivity; it is not a calibrated number of independent tests. External effective counts require an explicit rationale. Duplicate candidates remain in the matrix and ledger.

No missing return is imputed, no unsuccessful candidate is removed and no calendar is shortened automatically. Full-family CSCV/empirical-variance DSR require all declared selectable candidates to have completed comparable finite histories. Independently computable single-candidate diagnostics remain available. Fewer than three observations, constant returns, NaN/Inf and nonpositive Sharpe sampling variance produce explicit unavailable results. Invalid shapes/counts/frequencies raise input errors. Unreachable MinTRL uses null plus a reason in `MetricValue`, not JSON Infinity.

The statistics use IID/asymptotic Sharpe assumptions. Non-Normal moments do not repair serial dependence or overlapping holdings. Short samples can be computed but do not establish asymptotic accuracy. PSR/DSR are plug-in tail statistics, not Bayesian posterior guarantees. CSCV complementary partitions are dependent; split count is not a count of independent Bernoulli trials. CSCV is not a substitute for time-ordered OOS validation.

## Independent and differential verification

Original sources inspected:

- Bailey & López de Prado, [The Sharpe Ratio Efficient Frontier](https://www.davidhbailey.com/dhbpapers/sharpe-frontier.pdf), equation (13), MinTRL observation units.
- Bailey & López de Prado, [The Deflated Sharpe Ratio](https://www.davidhbailey.com/dhbpapers/deflated-sharpe.pdf), equations (1)–(2) and pp. 9–10 numerical example.
- Bailey et al., [Pseudo-Mathematics and Financial Charlatanism](https://www.davidhbailey.com/dhbpapers/backtest-pseudo.pdf), Theorem 3.1/equation (3.2), approximation versus upper bound.
- Bailey et al., [The Probability of Backtest Overfitting](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf), CSCV construction.

The published DSR example uses annual Sharpe 2.5, 250 periods/year, 1,250 observations, skew −3, kurtosis 10, 100 trials and annual trial-Sharpe variance 0.5. Production summary APIs reproduce the printed null benchmark **0.1132**, DSR **0.9004**, and **0.9505** after reducing trials to 46, to the printed precision. The original MinBTL example of 45 independent configurations at target annual Sharpe 1 gives approximately five years (4.998087).

QRF is pinned to revision `9418295328632fbd73759b895cf137eed43f8303`. Its source is retrieved into a temporary external package only; none is incorporated into FactorLab. It is a differential target, not an oracle.

| Comparison | Result |
|---|---:|
| Expected maximum Sharpe absolute error | 0 |
| DSR, identical supplied moment convention, absolute error | 0 |
| DSR default population moments minus QRF sample-SD moments | −4.62338 × 10⁻⁶ |
| Single-statistic haircut maximum absolute error | 3.71401 × 10⁻¹¹ |
| CSCV/PBO, no ties, matched input | 0 absolute error |
| MinBTL, N=100 and target period Sharpe 0.1 | 640.395100308 observations, agrees within 1.4 × 10⁻¹² |
| Corresponding Gaussian upper bound | 921.034037198 observations |

QRF differences are deliberate: its PBO accepts cumulative PnL and inserts an initial zero difference; the comparator supplies a return panel with first row zero before integrating it. FactorLab accepts returns directly. Its index-based tie breaking is not copied. QRF's finite-sample moments use sample SD followed by raw averages, whereas FactorLab uses central moment ratios. The matched-moment test isolates equation parity from that estimator difference.

Tests also compare independent small-matrix enumeration, uneven blocks, batching/streaming, column permutation, symmetric ties, duplicates, high correlation, small candidate sets, short/constant/nonfinite histories, negative Sharpe, risk-free/annualization equivalence, failed search members, complete calendars and strict JSON.

A seeded synthetic experiment with 2,000 observations and 40 noise candidates produces PBO **0.585714**. Adding a persistent 0.006 daily signal to one candidate gives PBO **0**. Another finite pure-noise panel (1,000 candidates, S=8) gives PBO **0.2**: PBO need not equal 0.5 on each realized panel, and larger candidate count or more partitions is not an automatic calibration guarantee.

## Historical P14-04 diagnosis

Sources are frozen exports under `results/p14-04-alpha-discovery/accounts/{base,double_cost,execution_stress}`. Each diagnosed panel includes **all three selectable candidates**, 542 daily observations from 2025-05-08 through 2026-10-31. All three validation decisions were rejected; no rejected candidate was dropped. Their shared contract, selection-lock receipts and input return content are retained in `historical.json`.

Use the published net account `return` without deducting fees or slippage again. Cash days remain observations. Frequency is daily crypto, with 365 periods/year for presentation. Cost scenarios are separate replays, not nine independently searched strategies. Nonselectable controls and allocation benchmarks are excluded from the strategy-trial denominator. Twelve endpoint hypotheses are not twelve strategy trials.

PSR/MinTRL use an explicitly reported **annual target Sharpe 1**, converted to period units. DSR instead uses its estimated zero-null search benchmark.

| Scenario | Annual Sharpes: residual / crowding / liquidity | DSR: residual / crowding / liquidity | PBO (S=8, 70 splits) | Spectral heuristic |
|---|---|---|---:|---:|
| Base | 0.48687 / 0.66281 / −1.24955 | 0.30371 / 0.38237 / 0.00627 | 0.742857 | 2.45054 |
| Double cost | −0.00738 / 0.15994 / −2.43093 | 0.06502 / 0.09334 / 0.0000241 | 0.742857 | 2.45524 |
| Execution stress | −0.03813 / −0.07865 / −2.13765 | 0.09831 / 0.09022 / 0.0000954 | 0.914286 | 2.48875 |

With only three candidates and the declared λ≤0 convention, the middle rank counts in the event: uniform random OOS ranks would give a baseline of 2/3, not 1/2. The base PBO 0.742857 must therefore not be read as a large excess over a universal 0.5 benchmark.

No candidate exceeds the selected Sharpe target, so plug-in MinTRL is unreachable for all three scenarios. Selection-only MinBTL for three independent trials and annual target 1 is **265.45556 daily observations**; the available 542 observations exceeding that number does not establish skill. Full-family BHY reduces the positive base residual/crowding Sharpes to zero. Two-sided significance for the strongly negative liquidity strategy is not a positive-return discovery.

The evidence is explicitly `HISTORICAL_REUSE_NOT_FRESH_OOS`. This fixed three-candidate scope is not a ledger of all earlier research. Published full daily account matrices for the research/validation windows and earlier abandoned strategy searches are absent. No global historical-search DSR or validation-window PBO is inferred from these test accounts. The missing fourth screen-control account is not synthesized or promoted into the selectable family.

## Runtime, memory and reproducibility

Windows 11 x64, Python 3.13.9, NumPy 2.3.4; measurements include the loaded Python/scientific runtime. Batch size 128, streaming split output disabled (`retain_splits=False`). Peak working set is the process high-water mark through each measurement, not an isolated allocation delta.

| T × N | S | Splits | Time | Process peak working set |
|---|---:|---:|---:|---:|
| 542 × 3 synthetic | 8 | 70 | 0.0151 s | 142.8 MB |
| 2,000 × 100 | 16 | 12,870 | 2.8339 s | 147.9 MB |
| 2,000 × 1,000 | 8 | 70 | 0.0575 s | 193.1 MB |

The historical typed evaluator takes approximately 0.042–0.043 s per scenario, excluding JSON writing. CSCV iterates bounded batches and preaggregates fold moments; it never constructs all time-by-split masks. `max_splits` rejects exhaustive requests beyond its explicit budget. Retaining split details consumes output-proportional memory; `retain_splits=False` and a callback support streaming. No parallel infrastructure was added because the measured S=16 run completes in under three seconds.

Reproduce with the research environment (measurement command additionally needs psutil and authenticated `gh`):

```bash
python -m pytest tests/research/test_overfitting.py tests/research/test_overfitting_evaluation.py tests/research/test_model_robustness.py tests/research/test_research_evaluation.py tests/research/test_p10_04_external_validation.py tests/research/test_cross_sectional_statistics.py tests/research/test_model_inference_report.py -q
PYTHONPATH=src python examples/research/overfitting_diagnostics.py --output docs/validation/p19-01/historical.json
PYTHONPATH=src python tools/research/validate_overfitting.py --output docs/validation/p19-01/numerical-validation.json --qrf
```

## Files and delivery references

- New pure calculations: `src/factorlab/metrics/overfitting.py`.
- Search metadata and adapter: `src/factorlab/evaluation/overfitting.py`; explicit method added to `src/factorlab/evaluation/research.py`.
- Numerical/integration tests: `tests/research/test_overfitting.py`, `tests/research/test_overfitting_evaluation.py`.
- Real-data example: `examples/research/overfitting_diagnostics.py`.
- Differential/resource runner: `tools/research/validate_overfitting.py`.
- This report, `historical.json`, `numerical-validation.json` and `regression.xml` under `docs/validation/p19-01/`.

Implementation commit: [`e5959ab3`](https://github.com/Wind-Maker1001/FactorLab/commit/e5959ab3). Independent Draft PR: [#347](https://github.com/Wind-Maker1001/FactorLab/pull/347), targeting `main` from `feat/p19-01-overfit-diagnostics`. Delivery links are recorded in a subsequent documentation-only commit; the implementation reference above identifies the code and validation artifacts. The PR is not merged.

Remaining data gaps are the missing earlier search ledger and research/validation account panels; full Harvey–Liu simulation and public scheduling registration are outside this implementation. No changes to frozen results or production execution are required.
