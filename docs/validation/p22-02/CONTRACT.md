# Composable V2 research

Optional `factorlab.strategies.components` functions operate inside ordinary V2
`describe`/`decide` implementations. They do not own workers, accounts or orders.
The public helpers reuse existing factors and portfolio weighting. Price fields
retain their declared basis; raw closes are not silently adjusted.

`prepare_study` materializes the complete candidate list before building releases.
Each constructor configuration uses existing `build_package`/`install_package`;
financial scenarios replace explicit replay-definition sections. Dates, initial
cash and dated fees require no strategy source edit. Requested-capital admission
is unchanged. Each candidate dispatch owns its account, orders, JSON state,
checkpoint and Tracker store. Build failures and infeasible candidates remain in
the declared family and in the P19 `SearchEvidence` conversion.

Component implementation identity uses existing FactorLab `runtime_identity`,
exact dependency pins and package member hashes. The package evidence field
`component_runtime_sha256` binds the expected runtime source digest; the existing
loader rejects a different runtime before invoking package code. Other packages
without this optional binding keep their existing loading contract. Research
continues to use its existing persistent worker; production defaults do not change.

Universe and filters select only declared tradable symbols. Missing signals are
not imputed. Direction changes ranking rather than short-sale authority. Targets
are complete maps with explicit zero exits; an empty map retains holdings. The
strategy owns rebalance state, and hard-risk reductions take precedence over
cadence and bands. Warmup cannot trade. Model score references use explicit
`PREDICTION_<symbol>` aliases, separate from tradable symbols as required by V2;
receipts must publish scores under those reference identifiers. The component
maps the admitted reference scores back to trading symbols without granting
reference streams any trading authority.

## Historical evidence

`data.source_kind=HISTORICAL_REUSE` requires the named `historical_provenance`
input with `EX_POST_SESSION_RECONSTRUCTION`, `FIXED_RETROSPECTIVE_SAMPLE`, original
source receipt hashes and `independent_prospective=false`. Bar, security and action
inputs retain actual `available_at` and separate `replay_available_at` clocks.
Only the in-memory replay projection substitutes replay clocks; source files and
Tracker input receipts keep actual acquisition evidence. Bar replay clocks must
equal formal session closes and action clocks must equal effective session opens.
Security metadata is explicitly ex-post, not a historical point-in-time universe.
The unchanged `REAL_CANDIDATE` path still requires original availability clocks.

Corporate actions, identities, formal calendars and fees remain explicit inputs;
missing payment dates or unknown action coverage cannot be filled with fabricated
values. A long price panel alone is not financial replay qualification. This
historical-only mode does not extend USD-M warmup or benchmark capabilities.

The initial historical-clock counterexample tests pass (3 tests): exact calendar clocks,
explicit retrospective provenance and financial parity with the unchanged replay
path. The component tests pass (7 tests), including failed-candidate preservation,
configuration identity, runtime binding and hard-risk precedence. These synthetic
counterexamples are not historical financial evidence.

`tools/research/p22_02_study.py` prepares 24 unchanged-source variants across
lookback, ranking direction, trend eligibility and rebalance cadence, plus an
invalid-window attempted candidate. It executes each through the existing Runner.

The measured installed-wheel study completed all 24 valid candidates in both
sequential and three-worker execution. Six financial tables match exactly for
every candidate; the original sequential outer timeout and explicit bundle
recovery remain separate records. See PERFORMANCE.md and checks.json for timing,
full-family statistics and historical qualification.

Focused review identified inconsistent effective risk caps and Decimal rounding
above the gross cap; both were corrected with targeted counterexamples. Receipt
analysis also preserves HISTORICAL_REUSE rather than promoting its source label.
TODO: Complete final installed-wheel workflow acceptance, checkpoint/state
comparison, model-composition scenario and remaining independent review coverage.
