# Independent correctness review

Independent review covered the replay controller, existing-engine callback, operator trust resolution, Runner registration and Tracker integration.

Three concrete findings were corrected:

1. Recovery parsed an unpublished torn JSONL append and could fail despite a valid committed checkpoint. Recovery now reads exactly the checkpoint-published receipt count and truncates the unpublished suffix before appending. A torn committed record remains an error. Tests append a partial record and require all committed decisions to remain unrepeated.
2. Initial checkpoint publication preceded journal creation. The journal is now created and flushed before the first checkpoint is published. A test interrupts initial checkpoint publication and resumes from the resulting orphan empty journal.
3. Callback-created targets omitted the existing precomputed-target causality check. The callback now rejects a close timestamp at or after the next opening timestamp. A supplied overlapping-session counterexample exercises the rejection.

A second independent inspection of the corrected sections found no remaining defect in these three fixes.

Checkpoint publication defines the durable decision boundary. A decision whose receipt has not reached the atomic checkpoint may be recomputed after interruption; already published decisions are reconstructed without calling `decide` again. Package code remains decision-only trusted local code, so replay does not authorize external trading side effects.
