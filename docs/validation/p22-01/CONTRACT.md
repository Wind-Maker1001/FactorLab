# StrategyPackage historical research

## Submission and trust

`strategy_package_replay` is a CPU Research Runner entry discoverable through the formal P22-06 `capabilities` and `describe strategy_package_replay` interfaces (`metadata_status: "DECLARED"`), with structured RFC 6901 diagnostics via `validate --json` and `plan --json`. It consumes data-only named inputs and an immutable V2 `package_id`; it does not accept Python modules, archives, entrypoints or a submission-controlled `trusted` flag.

The operator sets `FACTORLAB_RESEARCH_STRATEGY_ROOT` to a local release directory populated with the existing `install_package` API. Packages in this root are authorized trusted Python. The root is host configuration, not an uploaded input. Each run resolves `<root>/<package_id>` and verifies the existing package manifest and member identities before invoking the existing isolated worker. The worker is not a sandbox for malicious Python.

Constructor parameters belong to the package's `configuration`. Change supported constructor parameters by building a new package from the same source; its package identity changes. Research dates, fees, capital and output retention belong to data configuration and require no strategy source edit.

## Definition

The definition has `schema_version: 1`, `package_id`, `market`, `symbols`, `window`, `account`, `execution`, `evaluation`, `data` and `output_level`.

- `symbols`: trading instruments, matching the package declaration. Reference symbols remain in V2 data requirements and cannot receive orders. Historical universe membership is separate identity evidence, not an implicit extension of trading symbols.
- `window`: UTC `warmup_start`, `start`, `end`; the market calendar determines eligible daily sessions.
- `account`: positive `initial_cash`, currency. Each task owns independent account and checkpoint state.
- `execution`: explicit `previous_close_next_open` schedule and `gross_cap` risk budget. Market-specific restrictions and fees remain authoritative.
- `evaluation`: benchmark binding, periods per year and risk-free rate. Portfolio evaluation uses the existing ResearchEvaluation contract. Synthetic research is labelled `SYNTHETIC`, never historical financial qualification.
- `data`: `source_kind`, `source_id`, immutable `data_version`. Input file receipts are recorded by ExperimentTracker.
- `output_level`: `summary`, `standard`, `full`. The retained evidence must be read together with the output policy; summary is not a complete event audit.

## Inputs

Required logical inputs are `definition`, `bars`, `calendar`, `securities`, `fees`, `actions`. `benchmark` and `reference_observations` are explicit additional inputs where applicable. Direct replay resumes from `checkpoint.json` and `decision_receipts.jsonl` in the same output directory; Runner submissions do not upload recovery checkpoints. All files use the Runner's existing portable data formats and path restrictions.

Calendar, security identities, dated fees and action coverage use existing cross-market contracts. Empty action events still require explicit coverage. Calendar coverage includes settlement sessions beyond the replay end; those sessions are not strategy observations.

Reference observations carry canonical UTC observed/effective times, declared source and payload. Feature/prediction provenance is retained; `known_at` must not exceed the decision time. Manual reference eligibility alone is not model lineage qualification.

Receipt-based predictions use `prediction_definition` plus named `prediction_receipt_*` files. The descriptor contains `rolling` (the existing RollingDefinition) and `receipts` entries with `input`, pinned `receipt_id` and `model_identity`. Existing PredictionReceipt and rolling admission verify training/selection maturity, training and artifact clocks, generation/publication, role, target and symbol coverage. Host calendar and package requirements determine decision clocks and the expected universe; the descriptor cannot supply them. When `effective_at` is omitted, each target's reference effective clock uses `min(target_date_utc_midnight, known_at)` so causal pre-session publications remain admissible while `payload.date` retains the exact target civil session. During replay, receipt-derived prediction streams are bound strictly to the current target session (`payload.date == current_session_date` and `observed_at <= decision_clock`): future target dates are never delivered, missing or late target predictions raise `ReferenceUnavailable` without falling back to earlier sessions, and `history_limit > 1` admits only matured targets `<= current_session_date` (including up to `history_limit - 1` causally admitted preceding calendar sessions). Candidate exclusions and coverage are persisted to `prediction_candidates.parquet` and `prediction_coverage.parquet` before replay execution so fail-closed gaps retain complete admission audits. Historical reuse retains actual clocks and explicit replay clocks, never independent prospective status. Direct trusted-local receipt loading can additionally verify an existing frozen model bundle (`bundle_path`/`bundle_id`) and an existing `DataVersionStore` (`data_store_path` matching `training_data_id`); Runner does not upload bundle or warehouse directories.

The research helper `freeze_and_register` uses existing prospective contract persistence and maintenance materialization to freeze the supplied research binding and create WAITING observation nodes. It does not execute handlers or launch a strategy; historical replay cannot qualify as independent observation. A future funding forecast target does not make the forecast knowable early; knowledge time remains independently bounded.

## Financial capability boundary

The initial adapters connect existing US cash-equity and China A-share daily accounting. A-share identity is research-only; no production gateway or account is introduced. US unsettled cash and China lot sizes/share sellability retain their own rules. No market aliases or target/quantity conversions are used to force compatibility.

Unsupported decision kinds, schedules, instruments and explicit limit-order lifecycles fail with a capability reason before package execution. Protocol support alone is not replay-engine support.

The additional USD-M research adapter is bounded to the existing `PaperStrategyExecution` contract: `execution.simulation=injected_quote_full_fill_unlevered_usdm`, explicit quantity steps and fee rate, USDT collateral, signed target gross at most one, explicit `data` provenance and `evaluation` contract (defaulting to 365-day annualization for 24/7 perpetuals), and no inferred terminal liquidation. Its `events` artifact supplies V2 observations, complete causal quotes and settlement rates/marks (positive `mark_price`). Quotes are persisted atomically via `TradingController` before `book_funding` so settlement bars always deliver current mark prices and equity to `strategy.decide()`. Hypothetical funding payments use inventory held before the decision; the existing paper account owns fees, realized/unrealized PNL and collateral. Fill evaluation tables use explicit datetime/float64 dtypes and compute `turnover = executed_notional / initial_cash` so valid zero-fill HOLD studies complete `ResearchEvaluation`, Tracker and bundling cleanly without synthetic zero trades. Mid-run recovery explicitly calls `controller.reconcile()` on restored SQLite paper stores. `output_level` controls retention (`summary` keeps `definition.json`, `study.json`, `evaluation.json`, `performance.json`, `worker_receipts.json`; `standard` adds `accounts.json`, `decisions.json`, `orders.json`, `fills.json`, `funding.json`; `full` additionally persists decision events in `pending.json` and `decision_receipts.jsonl` so recovery reconstructs the complete `events.json` audit without re-invoking committed decisions or imposing storage overhead on `summary`/`standard`). The retained settlements are labelled historical simulated settlements, not exchange confirmations. This is not a participation/delay/partial-fill matcher and does not extend the official Funding Carry prospective protocol. Installed-wheel Runner acceptance and bounded independent review of this adapter are recorded at commits `61672a47` and `46c6ff60`.

`consume_replay` connects actual cash replay returns/equity, dense actual positions and fills to existing cross-strategy inputs. Capital pools are explicitly run-scoped; net equity already includes costs. TCA uses explicitly reconstructed single-fill analytical units and links the preceding decision receipt and known close benchmark. It retains actual fees and rejection tables; original requested quantities/cancellations, arrival price, network latency and market impact remain unavailable. It cannot certify original-order lifecycle completeness. `surface_row_from_replay` maps completed replay evaluations to P19 `SurfaceRow` (validating `dataset_id`, `benchmark_id`, `periods_per_year` and synthetic qualification, normalizing `maximum_drawdown` to a nonnegative loss fraction) to feed existing `diagnose_stability` and `FrozenObjective`. `analyze_replays` calls existing P21-02 risk diagnostics, P19 `bootstrap_uncertainty`, and (when an explicit `SearchEvidence` ledger is supplied over a comparable aligned panel) P19 `evaluate_overfitting` using actual replay `periods_per_year`/`risk_free_rate`; a replay count is never fabricated into a search trial count.

Research replay (`run_replay` and `run_funding_replay`) defaults to an opt-in isolated persistent research worker (`persistent_worker=True`, one package-bound clean-env audited subprocess per replay run, with fresh strategy instantiation per decision and `atexit`/timeout reaping). Production `LoadedStrategy.from_strategy_package(...)` retains `persistent=False` one-shot isolation unchanged.

Existing `strategy_replay`, Tier-2 and Custom Strategy contracts are unchanged. In particular, a positive Custom Strategy entry signal is not reinterpreted as continuous target rebalancing.

## Time and recovery

Only complete, available observations enter a bounded V2 event. The strategy never receives the future table or a full-history growing prefix. The account projection is the simulated account at the decision time. Orders generated at a close cannot use the next session's opening data in their decision.

`historical: true` is reserved for observation-only warmup, not all research decisions. Checkpoints remain JSON and package-bound. Recovery must bind the same definition, input identities and committed decision prefix; reconstruction of the existing financial ledger must not invoke strategy code for already committed decisions.

## Evidence

- [Compatibility and explicit refusals](COMPATIBILITY.md)
- [Installed measurement](PERFORMANCE.md), [baseline raw timings](PERFORMANCE.json), [follow-up 4-way & large-panel timings](PERFORMANCE_FOLLOWUP.json), [preparation](PREPARATION.json)
- [Original installed dispatch](INSTALLED_RUN.json), [merged installed acceptance (`61672a47`)](INSTALLED_ACCEPTANCE.json) and [Codex PR #387 fixes installed acceptance (`46c6ff60`)](CODEX_FIXES_ACCEPTANCE.json)
- [Downstream B1/B2/B3/B4 integration evidence](DOWNSTREAM_INTEGRATION.json)
- [Reproduction and downstream evidence boundaries](REPRODUCE.md)
- [Independent correctness review and regressions](REVIEW.md)
