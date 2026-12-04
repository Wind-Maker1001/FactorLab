# Traded Grid conditional-history protocol

Frozen numerical design: [`configs/research/p19_r01_traded_grid_protocol.json`](../../../configs/research/p19_r01_traded_grid_protocol.json). Data admission: [grid-data-preparation.json](grid-data-preparation.json). Status: **frozen account campaign completed; installed robustness/stress dispatch succeeded; new-account nonfeedback funding overlay completed**. The executable definition uses the existing optimized regime runner with explicit native GridConfig/GridRules; P19-06's relative geometry and no-reseed defaults remain unchanged for its original studies.

## Question and temporal qualification

Does frozen causal state conditioning improve the mean net daily account return of the already-traded R04B geometric Grid over fixed parameters and exposure controls? The known-opportunity window is NVDAUSDT [2026-05-14, 2026-08-12), selected from existing 17-fill/eight-cycle evidence. It is conditional historical reuse, not untouched OOS. Existing account outcomes and the relaxed historical listing admission are disclosed in [Grid evidence](../../research/grid-funding-execution-evidence.md).

The fixed 90 days are split chronologically into 30-day train [May 14, June 13), validation [June 13, July 13), and Test [July 13, August 12). This avoids acquiring or inventing an earlier warmup history. All 2,160 original rows remain in one source; preparation writes row references, not copied market payloads. The known 17 fills refer to the old whole-window account, **not** a promise that the new 30-day Test trades. No outcome-dependent window extension, alternate split or Test rescue is permitted. Thirty Test days provide limited effective blocks; insufficient/degenerate inference is a legitimate result.

## Frozen economics and states

Preserve the original absolute bounds 163.472–245.208, anchor 204.34, eight geometric levels, 1000 USDT/zero inventory, 0.1-base orders, 1-base inventory cap and 1000-USDT cash commitment. TTL is 100 hours; original B has at most 20 expiry reseeds at 100-hour intervals. Breakout pauses rather than silently rebuilding or restarting. The scheduled budget adds the existing full-position budget exit; it must not change the original geometry, create a new account on state change or restart an exited account. The P7 label B refers to reseeding/pause, **not** the new P19 trend-conditioning arm B.

Base fee/slippage 4/6 bp, 1% participation, 0.01 quantity/tick steps, minimum notional 5 USDT, existing later-observation close-only execution. Intrabar highs/lows cannot manufacture fills. No terminal liquidation; report residual inventory separately from completed-cycle profits. Preserve original full-collateral assumptions and conditional current rules. Stress 8/12 bp is evaluated after selection through the native fixed-schedule stress entry and cannot select parameters.

The primary account remains **unfunded**. A separate holdings overlay uses signed holdings before each settlement and historical mark/rate; regular-only and explicit Special applicability scenarios remain separate. It does not feed cash or trading decisions, change candidate selection or enter the primary p-value. Recovered historical marks/rates and applicability are bound in [traded-grid-funding.json](traded-grid-funding.json); the old account quantities and funding are not reused. Both scenarios contain 90 Regular Test events and zero funding; the single historical Special is outside Test.

Trend: signed trailing 168-hour return, training absolute-return 0.33-quantile symmetric RANGE band including boundaries. Volatility: 24-return sample standard deviation, training median, equality LOW. Fit jointly valid training observations only (minimum 100), freeze thresholds through validation/Test. Completed-close states affect only subsequent observations. Missing states use the fixed candidate/budget; sparse validation states (fewer than 24 observations) fall back before enumeration with declared identities preserved. OI/on-chain data do not enter these states.

## Selection and controls

Entry factors [0.5, 0.75, 1.0]; HIGH risk [0.5, 0.75, 1.0]; LOW 1.0. Select complete validation-account mean net daily return, declared-order ties. Retain three fixed, 27 declared trend-map and three risk identities even when sparse-state fallback creates duplicate effective executions. Every failed/unfinished candidate, its reason, parameter map, metrics and daily panel stays in the ledger; duplicate effective accounts may be reused without deleting declarations.

- A: validation-selected fixed entry, fixed additional risk 1.
- B: validation-selected trend entry map, fixed risk 1.
- C: fixed entry, validation-selected volatility risk map.
- D: reuse B and C, no joint optimization.
- STATIC: fixed entry, constant scale clipped from validation mean exposure D/A; zero A exposure is explicitly NO_BASELINE_EXPOSURE.

Each validation candidate has its own account. Each Test arm has one continuous account over the full Test, no state-subset return stitching or cash reset. Complete every selection and write its immutable lock before any new Test account payoff. The exact original full-window account is already available and is not rerun as another experiment.

## Inference and execution admission

One primary contrast, Grid D−A mean paired daily net return, greater-direction alpha 0.05. Separate five-contrast Holm secondary family: B−A, C−A, D−B, D−C, D−STATIC. HAC lag 5; moving-block length 5 days; synchronized stationary mean length 5; 2,000 bootstrap repetitions, seed 19101, 95% intervals, minimum 20 daily observations. Include inactive days and retain synchronized rows. Report Sharpe, drawdown and CVaR95 contrasts, including null/undefined diagnostics. Percentile intervals are not null p-values. Scoped validation-only PSR/DSR/PBO/MinTRL/MinBTL use six CSCV partitions and annual target Sharpe 1; they do not certify the reused Test. No new market-permutation family or budget is declared at this stage; existing negative results receive no significance-budget expansion.

The optimized public entry now accepts the exact original native configuration/rules and scheduled budget. Six focused preparation/public-entry tests passed in 24.36 seconds, including real Grid-only audit execution and futures conservation (`equity = cash + unrealized P&L`). The prepared immutable version is `af0149626e4f87907b723af273d6d14cb149055c950de80d8c03268e877fbc52`; source commit `0cce077a459d1f39add3dcc62f23d9a886659480` pins the installed campaign. Completed selection/account evidence, all 33 candidate declarations and paired inference are retained in [traded-grid-evidence.json](traded-grid-evidence.json), with [candidate daily panels](traded-grid-validation-daily.csv). The installed follow-up dispatch succeeded in 21.075 seconds; [follow-up receipt](traded-grid-followup.json) retains reused objectives, native cost stress and baseline composition reconciliation. The retained P7-R09 event table and P7-R05 historical source receipt recover all 279 events; existing overlay algorithms consume only settlement fields against completed Test fills. The concrete-file manifest also passed one installed synthetic public delivery acceptance in 14.983 seconds; see [delivery receipt](traded-grid-delivery.json). Primary accounts explicitly use an empty funding schedule, not fabricated observed zero rates.

## Data preparation reproduction

```bash
python -I tools/research/prepare_traded_grid_inputs.py \
  --snapshot <certified-run-directory>/bde00b2f948842e2b8c2a00465a9f8c6 \
  --protocol configs/research/p19_r01_traded_grid_protocol.json \
  --output <new-grid-data-preparation.json>
```

For executable portable inputs, build the research wheel at the chosen full source commit, then:

```bash
python -m tools.research.prepare_traded_grid_campaign \
  --snapshot <certified-run-directory>/bde00b2f948842e2b8c2a00465a9f8c6 \
  --protocol configs/research/p19_r01_traded_grid_protocol.json \
  --template configs/research/p19_06_regime_optimization.json \
  --output <new-portable-input> --commit <full-wheel-commit>
factorlab-research dispatch --manifest <new-portable-input>/manifest.json \
  --output <new-dispatch-output> --wheel <pinned-research-wheel>
python -m tools.research.prepare_traded_grid_followup \
  --study <completed-study> --prepared <new-portable-input> \
  --robustness-protocol configs/research/p19_08_parameter_robustness.json \
  --output <new-followup-input> --commit <full-wheel-commit>
factorlab-research dispatch --manifest <new-followup-input>/manifest.json \
  --output <new-followup-output> --wheel <pinned-research-wheel>
python tools/research/summarize_traded_grid_campaign.py \
  --study <completed-study> --followup <new-followup-output> --output <compact-evidence-directory>
python -m tools.research.overlay_traded_grid_funding \n  --study <completed-study> \n  --settlements docs/validation/p7-r09/R04B-base-baseline-funding-settlements.csv \n  --output <new-overlay-output> --compact <compact-evidence-directory>
```

The follow-up reuses validation accounts and existing P19-08 rules diagnostically; it does not reselect or rerun the revealed Test. Its four native execution-sensitivity runs include baseline composition checks for the two frozen schedules.

The original admission-only command checks the frozen source and complete calendar, writes train/validation/Test row references and executes **zero** accounts. It does not inspect or select window returns. The external source locator is operational provenance, not a portable repository dependency; source generation, manifest and bars identities are in the protocol.
