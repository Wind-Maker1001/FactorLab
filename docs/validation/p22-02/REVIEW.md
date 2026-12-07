# Focused independent source review

Review baseline: `e9dad181ae15e67ad4baf3bc9fa2f92d22e7ac41` (PR #399).
An independent read-only session inspected the published PR and corresponding
head sources, without modifying the implementation or rerunning historical data.

## Confirmed finding

`prediction_scores` consumed the last generic prediction as if it were admitted
for the current target session. The manual reference path in cash replay selects
last-known observations by publication time; unlike pinned receipt admission,
it permits carry-forward. A Monday score could therefore be used on Tuesday with
no Tuesday prediction. V2 reference validation enforces causal publication but
not exact target dates. Generic reference carry-forward remains valid; the
exact-session component must impose its own target requirement.

The component now compares prediction payload.date with the current symbol's
closed-bar session date and raises ReferenceUnavailable for stale or undated
scores. Existing receipt admission and generic reference semantics are unchanged.
Regression covers normal, missing and late receipts plus stale and undated manual
predictions through the actual composed strategy/replay path.

## Codex P2: installed-wheel acceptance selection

The installed component Runner test unconditionally read wheel-only
`research-build.json` during normal source discovery. It now reuses the existing
`FACTORLAB_ROUND2_WHEEL_COMMIT` opt-in: unselected source runs skip explicitly;
selected runs require the build file, matching commit and site-packages import.
Missing identity is an error, not a skip. The real Runner/Tracker dispatch,
strategy package loading and committed-checkpoint assertions remain intact.

Source regression: 15 passed, 1 explicitly skipped in 17.46 seconds. Selecting
wheel acceptance against source imports produced the expected FileNotFoundError
for the absent build identity (1 failed in 2.00 seconds), rather than skipping.
Inspection of the other five test files added or changed in this branch found
no additional wheel-only identity or installed-path assumptions.

Fixed-commit wheel `7b11243d` was built and force-installed without dependencies
into the isolated acceptance environment. With `python -I`, pytest source
pythonpath disabled and the explicit commit selector, the real component Runner
workflow passed: **1 test in 13.44 seconds**. The test verified site-packages
loading, matching embedded build identity, terminal candidate completion and a
committed checkpoint through the existing Runner/Tracker/package path.
Earlier historical, performance and independent-review evidence remains unchanged.

## Coverage

Initial review covered candidate dispatch/state ownership, runtime binding,
allocation/risk helpers, failed-candidate retention and changed Runner/Tracker
contracts. Prediction consumption was cross-checked against complete features,
composition, replay and event-validation sources. Independent exact-rational
checks at Decimal precision 2 with three rounding modes found no gross-cap breach.

Follow-up review traced prepare_study → dispatch/stage → run_batch/start_task →
package workload → run_replay → finish_task/Tracker. Each candidate has separate
archive, definition, manifest, dispatch root, Tracker store and task work/output.
Only declared source inputs are copied into shared preparation storage; dispatch
copies them into its own staged inputs. Tracker records hashes of all logical
inputs plus definition, package, source commit, window, qualification and costs.
Replay identity covers definition/input hashes/manifest; checkpoint and journal
recovery verifies that identity and receipt/state chain. Every replay constructs
its own account engine, histories and state. Futures map back to their candidate
records. Preparation and dispatch failures remain in results and SearchEvidence.
The authorized release root and read_package retain existing pinned V2 checks.
No additional concrete defects were found in these paths.

The correction's target-date approach was independently checked against standard
US XNYS and China daily-close calendars, including US DST and half-day close:
closed-bar UTC date equals the admitted target session date. This example does
not claim arbitrary custom overnight calendars. Generic reference behavior remains
unchanged. Independent read-only correction review also checked the final helper's
use of worker-decoded timezone-aware datetime values and rejection before score
consumption.

Post-correction targeted source regression passed: **32 tests in 18.31 seconds**
(`test_composed_predictions.py`, `test_strategy_components.py`,
`test_strategy_package_models.py`). All five composed prediction scenarios run
through package loading and the strategy worker. This is source regression,
not a replacement for the earlier installed-wheel evidence.

Previously measured 24-variant parity, checkpoints, 25-attempt search evidence,
representative performance and installed-wheel results retain their original
commit identities. This review does not relabel them as results of a later build.
