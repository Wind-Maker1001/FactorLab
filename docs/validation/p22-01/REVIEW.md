# Independent correctness review

## Follow-up validation

Targeted source-tree tests exercised model identity and causal rolling admission, future training/selection/publication exclusions, historical-reuse clocks, freeze/WAITING-state registration, actual receipt-fed package replay, two actual cash accounts into risk/TCA/P19 bootstrap, explicit missing execution facts, fee reconciliation and code-upload rejection. The additional USD-M tests exercised signed positions, funding, fees, independent accounts and recovery after account execution but before checkpoint publication. Its append journal retains only checkpoint-published rows on recovery.

TODO: complete a bounded independent review and installed-wheel acceptance of the follow-up changes. The original review below applies only to the original delivery.

## Original delivery

Independent review covered the replay controller, existing-engine callback, operator trust resolution, Runner registration and Tracker integration.

Three concrete findings were corrected:

1. Recovery parsed an unpublished torn JSONL append and could fail despite a valid committed checkpoint. Recovery now reads exactly the checkpoint-published receipt count and truncates the unpublished suffix before appending. A torn committed record remains an error. Tests append a partial record and require all committed decisions to remain unrepeated.
2. Initial checkpoint publication preceded journal creation. The journal is now created and flushed before the first checkpoint is published. A test interrupts initial checkpoint publication and resumes from the resulting orphan empty journal.
3. Callback-created targets omitted the existing precomputed-target causality check. The callback now rejects a close timestamp at or after the next opening timestamp. A supplied overlapping-session counterexample exercises the rejection.

A second independent inspection of the corrected sections found no remaining defect in these three fixes. The integrated package/workload/example/compatibility/registration and existing cross-market regression run passed 341 tests in 199.59 seconds on Python 3.14. The subsequent focused example/recovery run also passed after switching the external fixture to eligible IBM/ORCL common-stock identities. A separate legacy-entry, Custom Strategy and replay regression passed 39 tests in 25.81 seconds. Later fill-metric integration passed the focused replay suite, including checks that evaluation trade counts and transaction costs equal the actual ledger.

Checkpoint publication defines the durable decision boundary. A decision whose receipt has not reached the atomic checkpoint may be recomputed after interruption; already published decisions are reconstructed without calling `decide` again. Package code remains decision-only trusted local code, so replay does not authorize external trading side effects.
