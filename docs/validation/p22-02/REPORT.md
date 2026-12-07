# Composable strategy research

The optional Python components reuse V2 packages and replay rather than adding an
execution engine. Constructor configurations remain content-addressed package
inputs; account, mutable JSON state, orders, checkpoint and Tracker output belong
to each candidate. Runtime binding uses the existing installed-source identity.

## Capability mapping

| Requirement | Existing machinery and thin integration |
|---|---|
| Component composition | Factor.compute, deterministic score intersection/ranking, existing equal_weights, V2 DecisionV2 |
| Immutable variants | build_package/install_package configuration, member hashes, dependency pins and runtime_identity |
| Independent execution | Existing replay account engine and persistent research decision worker; independent dispatch per candidate |
| Resource admission | Existing Runner probe/selection and aggregate study reservation |
| Financial surfaces | replay_surface_binding, surface_row_from_replay, Parameter Surface and FrozenObjective |
| Full search accounting | SearchEvidence includes all 25 declarations, including invalid_window |
| Risk and costs | consume_replay/analyze_replays, original net account returns and ledger/TCA fee reconciliation |
| Prediction admission | Existing pinned PredictionReceipt lineage and exact-target reference admission |

## Historical evidence

The fixed retrospective three-equity panel covers 2011 sessions, including 61
observation-only warmup sessions and 1950 evaluation sessions. Quote prices and
98 explicit cash dividends are kept separate. Actual acquisition clocks remain
in source evidence; reconstructed historical clocks do not establish a PIT
universe or independent prospective result.

The 24 valid configurations completed both sequential and three-worker execution.
NAV, positions, trades, rejections, actions and execution audit compare exactly.
All 24 checkpoints match with 2011 committed decisions each and distinct replay
identities. The sequential outer bundle timeout retains its original failure;
only the existing successful task/bundle was recovered into the financial ledger.

All 25 attempted candidates remain in search evidence. DSR/PBO are
NOT_COMPUTABLE because the invalid-window attempt has no return series. Successful
candidate PSR/MinTRL are calculable but do not override historical qualification.
FrozenObjective refuses objective selection on HISTORICAL_REUSE. Independent
accounts reconcile fees to floating-point precision; they are not a pooled
portfolio or P17 dynamic-budget replacement.

## Focused fixes

Risk construction and hard-risk detection share the same effective budget/scale
limit. Decimal allocation and risk shrinkage consume a declared-order rounding
budget so aggregate exposure cannot exceed its cap. Receipt evidence preserves
original source_kind separately from TCA source category. Installed diagnostics at
4dad7409b5451335396848f28ecc54230073b89f retain HISTORICAL_REUSE across all 24
accounts. See checks.json and PERFORMANCE.md for measured identities and evidence.

The composed-model counterexample initially exposed an invalid overlap between
reference and trading identifiers. Predictions now use explicit PREDICTION_<symbol>
reference aliases, preserving the existing V2 separation rule. Missing and late
current-target predictions are rejected by existing admission without stale-score
fallback. The first combined main-compatibility run passed 40 existing tests;
the new model tests were repaired separately for fixture calendar and event-ID
format assumptions.

## Remaining acceptance

Final isolated wheel 2b219965dea33cf9c9d40302ff8d1d01a8702d77 passed
43 targeted tests in 37.04 seconds: composed on-time/missing/late predictions,
components, model admission, receipt analysis and latest-main storage migration.
Imports resolve to the isolated environment's site-packages with source pythonpath
disabled. The model-composition fixture is synthetic causal evidence, separate
from the real historical performance campaign.

The frozen two-candidate installed Runner supplement completed both arms with
exact financial-table equivalence. Sequential wall time was 612.415749 seconds
and two-worker wall time 384.649487 seconds; sampled simultaneous process-tree
peak RSS was 512364544 and 1167503360 bytes respectively. The approximately
1.592 elapsed ratio applies only to this subset and its ordered cache conditions.
See PERFORMANCE.md for the frozen measurement commit and sampling contract.

The final-code wheel also passed a real Runner/Tracker synthetic workflow in
11.48 seconds, from component package preparation and runtime-bound loading to
terminal success and committed checkpoint. The fixture's unrelated reference
stream was removed after initial admission correctly refused undeclared input.
This bounded acceptance does not rerun the historical campaign. Independent
read-only source review at e9dad181 covered instance/account isolation, immutable
input sharing and identity, risk/Decimal caps, prediction availability, complete
candidate retention, result binding and Runner/Tracker/package integration.
It found one defect: generic manual predictions could carry yesterday's score
into the exact-session composition. The helper now rejects stale or undated
targets while preserving generic reference semantics. See REVIEW.md for the
cross-file call-chain coverage and correction review. Post-correction source
regression passed 32 tests in 18.31 seconds, including all five composed prediction
scenarios through the actual worker. Earlier installed-wheel evidence keeps its
original identity. A focused arithmetic
review identified conservative precision-dependent underallocation in the
rounding budget and ambient-context sensitivity in effective-cap multiplication
and current-weight summation. Exact subtraction precision, exact effective-cap
multiplication and rational current-weight aggregation address those paths.
Consumer-context rounded summation is additionally bounded; the final isolated
wheel regression above includes these arithmetic fixes.

Fractional LIMIT DAY, persistent grid orders/partial fills, unsupported USD-M
warmup/benchmark, P17 budget contracts and production isolation defaults are
unchanged. No full-system smoke or whole-project review is included here.
