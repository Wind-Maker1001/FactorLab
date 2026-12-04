# P20-03 — prediction receipts, frozen ensembles and rolling selection

## Financial scope

Contemporaneous model-score fusion and causal rolling-model selection are distinct from strategy-sleeve allocation. V179/V182 retain their native account and strategy semantics. Scores and disagreement statistics are not calibrated expected returns, probabilities or confidence intervals.

Historical R01 model outputs retain `HISTORICAL_REUSE_PSEUDO_OOS`; their real 2026 training/availability timestamps cannot establish 2023–2025 prospective availability. Upgraded receipts are new artifacts referring to unchanged source identities. No retraining is required. Formal model financial comparisons remain in P20-R01.

## Frozen protocol

The default is strict common security support with unchanged positive weights summing to one. Every definition declares ordered identities, directions, version, minimum member count, minimum security coverage and minimum cross-section. The alternative `renormalize` policy is explicit and records effective weights per security/date. Coverage denominators are caller-declared universes, not inferred from surviving predictions.

Raw-score fusion requires a common fitting-score semantic. Z-score fusion uses population standard deviation (`ddof=0`). Rank fusion uses average percentile ranks. Standardized/rank constant member cross-sections invalidate the date rather than inventing information. A sole member is an identity transform apart from its declared direction. Missing predictions, excluded securities, invalid dates and effective contributions remain visible.

Fusion publication has its own real generation/availability timestamp. Historical simulated availability is separate and requires reuse qualification. Legacy `prediction_at` is a historical signal date; exact actual generation/publication is not inferred from it or from checkpoint modification time.

## Reference audit

Qlib 0.9.7 `Collector` processes collected artifacts through declared processors; `Group` separates grouping and reduction. Its `AverageEnsemble` standardizes then averages with implicit missing-member exclusion; `RollingEnsemble` orders by prediction start and drops duplicate indices keeping the last. The rolling caller trains tasks with label truncation then collects `pred.pkl`/`label.pkl`. Those duplicate/missing semantics do not constitute causal availability admission and are not copied here.

Existing FactorLab ResearchModel/ModelSpec, dataset identity hashing, immutable model bundles, label entry/exit maturity audits, ResearchEvaluation, deterministic TopK and account engines are retained. Prediction-market code is not reused as a research-score namespace. Tracker top-level qualification semantics are unchanged; detailed prediction qualification belongs to the bound receipt.

## Public API and admission

`models.receipts.PredictionProvenance` binds original model, implementation, checkpoint, training/prediction dataset, feature, preprocessing/input geometry, experiment and window identities. `PredictionReceipt` owns unique session/security rows, score/status and distinct actual generation/availability and declared replay clocks. `save` publishes once; `load(expected_id=...)` checks the original bound identity. Missing actual clocks are explicit unknowns, not inferred from file modification time. `upgrade_exchange` maps legacy `valid` to `validation`, preserves source identities and real clocks, and does not require outcomes. `receipt_from_scores` accepts existing ResearchModel scores, including tabular and sequence model outputs, without changing the model interface.

`EnsembleDefinition` is versioned and reloadable by expected identity; `fuse_predictions` returns a common receipt, full member attribution and daily support/gap reasons. Publication time is the actual fusion invocation, not the historical target date.

`RollingDefinition` supports latest-available and explicit target-window rules. `assemble_rolling` requires explicit decision timestamps and expected universes. Live admission requires known actual completion, artifact availability, generation and prediction availability, fitting-label maturity and, when used, Validation-selection-label maturity. Cutoffs and maturity must precede the target and not follow the decision. Train/Validation receipts cannot enter executable candidate selection. Historical replay is opt-in, requires declared simulated clocks and retains reuse qualification. Model/window selection precedes security coverage; missing selected-model scores do not trigger older-model backfill. Candidate audit retains every version and exclusion reason. Exact-clock ties use stable artifact/model/window identities, not receipt hashes containing future rows.

`WalkForwardResult.prediction_receipts` adapts completed stage diagnostics and Test scores with explicit external provenance, checking both fitting and Validation maturity. `ResearchEvaluation.ensemble` reuses prediction evaluation for each directed member and fusion, with separate retrospective labels and fold receipts; it adds coverage, support-counted correlations, average-rank disagreements, tie fractions, error summaries, effective members and window stability. Score-space error and uncalibrated disagreement must not be interpreted as economic return error or confidence intervals.

`application.prediction_ensemble` reuses the existing deterministic TopK selector and US ExecutionEngine. Its score adapter is low-level non-admission plumbing; receipt-time admission is a separate operation. Missing scheduled days fail instead of shifting the calendar. Canonical versus reverse-symbol sorting is a declared sensitivity only; neither is claimed to eliminate symbol bias.

## Engineering proxy account protocol

The real-data walkthrough uses unchanged R01 FactorScore, Ridge and LightGBM results, the common four-feature matrix, and the corresponding adjusted Yahoo OHLC snapshot. Qualification is `HISTORICAL_REUSE_PSEUDO_OOS_ADJUSTED_PRICE_ENGINEERING_PROXY`. Prices supplied to engine raw-price fields are explicitly adjusted-coordinate proxy prices, not evidence of nominal trades. The scenario assumes fixed snapshot membership, no separate corporate-action cash in adjusted coordinates, zero slippage, commission 0.001/share with 0.2 minimum and sell fee 0.2 bps, existing US settlement calendar, cash benchmark, and marked terminal holdings without forced liquidation. Quoted volume does not establish capacity admission; no volume-capacity claim is made.

The frozen slice contains 23 securities, ten signal sessions and eleven account sessions from January 2023. Equal one-third model weights, daily Top5 and canonical/reverse ties are declared before execution. Cash plus position market value plus receivables reconciles to account equity; cumulative signed trade notionals less fees reconciles to cash. Source checkpoint reloads reproduce 5,750 Test scores per model to maximum absolute error below 9e-16. Original training and prediction artifacts remain unchanged.

## Executed evidence

The selected regression family covers 265 passing cases and one optional Zig-dependent skip. The final six new-feature test modules pass all 54 cases. The initial extended run had 258 passes and four failures caused by absent XGBoost; after installing the repository-pinned XGBoost 2.1.4, all 29 tests in the two affected suites passed. New receipt/fusion/rolling/diagnostic/account/stage-adapter tests include unknown and future clocks, Validation maturity, future-row tiebreak invariance, fixed weights, strict/renormalized missingness, constant/all-missing predictions, average ties, reordered inputs, immutable reloads and next-open cash-account reconciliation. Existing forward bundles, model-factory compatibility, causal invariants and ResearchEvaluation remain covered.

The real frozen-prediction proxy run completed all three methods and both predeclared tie orders. The compact ledgers, positions, targets, definitions and source-bound summary are in `evidence/`. These values identify engineering execution paths, not a formal model performance comparison:

| Frozen fusion | Executed trades | Total scenario cost (USD proxy) | Final normalized proxy NAV | Changed Top5 dates under reverse ties |
| --- | ---: | ---: | ---: | ---: |
| Raw score | 31 | 8.32222281345 | 1.02519426048 | 0 |
| Cross-sectional z-score | 44 | 12.89038937985 | 1.03942762389 | 0 |
| Average-rank fusion | 37 | 10.37297032812 | 1.05245138843 | 1 |

LightGBM has mean daily tied-observation fraction 0.7869565 on this slice. Rank fusion retains 0.2739130; average ranks do not invent distinctions within ties. Reverse ties change one Rank Fusion Top5 set by two symmetric-difference names, but not its executed trades, cash, holdings market value, costs or NAV on this slice. The target difference therefore must not be described as an actual financial-path difference. The synthetic selector tests separately demonstrate deterministic input-order invariance. Sorted member arithmetic fixes summation order without claiming symbol neutrality.

All methods have full declared prediction coverage on this slice. Member and fusion Rank IC/IC, undefined statuses, pair supports, errors, ties, contribution weights and window tables are emitted by the reproduction tool. The actual receipt generation timestamps vary on reproduction; fixed definitions and original source model/result identities do not.

## Reproduction

Use Python 3.14 with repository-pinned numerical/research test dependencies, cross-market calendar dependencies, LightGBM 4.6.0 and XGBoost 2.1.4. Set `PYTHONPATH=src` from the repository root. `SUITE_ROOT` refers to the unchanged R01 suite, `BUNDLE_ROOT` to its common matrices, and `PRICE_ROOT` to the matching adjusted OHLC snapshot with `csv/{SYMBOL}.csv`. `OUTPUT` must be a new directory.

```sh
python tools/evidence/p20_03_proxy.py --suite-root "$SUITE_ROOT" --bundle-root "$BUNDLE_ROOT" --price-root "$PRICE_ROOT" --output "$OUTPUT"
python -m pytest tests/research/test_prediction_receipts.py tests/research/test_prediction_ensemble.py tests/research/test_rolling_predictions.py tests/research/test_ensemble_diagnostics.py tests/research/test_ensemble_execution.py tests/research/test_walk_forward_receipts.py tests/research/test_research_evaluation.py tests/research/test_forward_model_bundle_phase4.py tests/research/test_model_factory_reference_compat.py tests/research/test_walk_forward_stage_diagnostics.py tests/research/test_signal_propagation.py tests/research/test_causal_invariants.py -q
```

The tool verifies source checkpoint and prediction checksums, reloads FactorScore/Ridge/LightGBM checkpoints, reproduces existing Test predictions, writes independent upgraded receipts, evaluates frozen fusion and runs existing accounts. It never fits models, replaces original artifacts, selects weights using Test outcomes, or registers a second public research entrypoint. Original source qualification and R01 financial admission remain unchanged.
