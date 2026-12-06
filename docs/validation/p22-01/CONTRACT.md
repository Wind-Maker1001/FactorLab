# StrategyPackage historical research

## Submission and trust

`strategy_package_replay` is a CPU Research Runner entry. It consumes data-only named inputs and an immutable V2 `package_id`; it does not accept Python modules, archives, entrypoints or a submission-controlled `trusted` flag.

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

Reference observations carry canonical UTC observed/effective times, declared source and payload. Feature/prediction provenance is retained; `known_at` must not exceed the decision time. This is an observation eligibility check, not an audit of model training lineage. A future funding forecast target does not make the forecast knowable early; knowledge time is independently bounded. The current adapter must reject a declared funding execution requirement it cannot account for.

## Financial capability boundary

The initial adapters connect existing US cash-equity and China A-share daily accounting. A-share identity is research-only; no production gateway or account is introduced. US unsettled cash and China lot sizes/share sellability retain their own rules. No market aliases or target/quantity conversions are used to force compatibility.

Unsupported decision kinds, schedules, instruments, explicit limit-order lifecycles or perpetual funding economics must fail with a capability reason before package execution. Protocol support alone is not replay-engine support.

Existing `strategy_replay`, Tier-2 and Custom Strategy contracts are unchanged. In particular, a positive Custom Strategy entry signal is not reinterpreted as continuous target rebalancing.

## Time and recovery

Only complete, available observations enter a bounded V2 event. The strategy never receives the future table or a full-history growing prefix. The account projection is the simulated account at the decision time. Orders generated at a close cannot use the next session's opening data in their decision.

`historical: true` is reserved for observation-only warmup, not all research decisions. Checkpoints remain JSON and package-bound. Recovery must bind the same definition, input identities and committed decision prefix; reconstruction of the existing financial ledger must not invoke strategy code for already committed decisions.

## Evidence

- [Compatibility and explicit refusals](COMPATIBILITY.md)
- [Installed measurement](PERFORMANCE.md), [raw timings](PERFORMANCE.json), [preparation](PREPARATION.json)
- [Final installed dispatch, Tracker metrics and bundle receipts](INSTALLED_RUN.json)
- [Reproduction and downstream evidence boundaries](REPRODUCE.md)
- [Independent correctness review and regressions](REVIEW.md)
