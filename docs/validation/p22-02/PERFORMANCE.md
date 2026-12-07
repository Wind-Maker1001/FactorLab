# Measured historical study performance

The installed sequential campaign uses 24 valid configurations, three equities
and 2011 observations per configuration (61 observation-only warmup sessions).
Every inspected candidate used one persistent decision worker for 2012 requests
(one description and 2011 decisions). No account state is shared across candidates.

Retained worker telemetry yields the following bounded comparison. Durations are
wall-clock seconds, not CPU time; request gaps include host-side replay work and
any machine scheduling or suspension. These figures are not parallel speedups.

| Candidate | Requests | Request wall | Decision stage | Dependency preparation | Between-request wall | Maximum gap |
|---|---:|---:|---:|---:|---:|---:|
| variant_02 | 2012 | 39.925 | 23.749 | 1.013 | 261.047 | 0.947 |
| variant_03 | 2012 | 34.221 | 20.552 | 0.666 | 8377.279 | 8151.993 |
| variant_16 | 2012 | 20.730 | 10.082 | 0.563 | 160.745 | 0.446 |

The anomalous candidate completed its financial worker successfully (exit code
zero), retaining all financial tables, evaluation and checkpoint. Its outer
bundle failed after elapsed wall time exhausted the batch allowance. A single
8151.993-second gap between worker requests accounts for most of the anomaly;
worker startup and decision computation do not explain it. Windows System events confirm machine sleep during this gap: Kernel-Power event
42 at entry, Power-Troubleshooter event 1 at resume, and Kernel-General's clock
correction of 8149917 ms. The request gap spans local 05:48:00–08:03:52 on
2026-12-07. This is machine suspension, not a stalled strategy or dependency load.
The retained samples.npz contains 25 entries and passes ZIP CRC validation; its
internal report and task outcome are SUCCEEDED with the expected Tracker linkage.
The outer dispatch timeout is retained separately; existing financial artifacts
and the complete bundle can be reused without replaying the candidate. Do not present the
anomalous elapsed time as a representative sequential baseline or infer an
optimization benefit from excluding it in only one arm.

At the 2026-12-07 08:47 local inspection, 16 valid candidates were completed,
variant_17 was actively producing decisions, six were pending, and variant_03 had
an outer bundle failure. Recent completed candidates took approximately 172–187
seconds each. The invalid-window attempt remained independently NOT_COMPUTABLE.
The active replay process used approximately 230 MiB RSS, its persistent worker
94 MiB and the study coordinator 152 MiB. These are concurrent observations, not
measured peak memory. The active worker's CPU and I/O counters increased and its
decision receipt file continued updating. Dependencies were already localized;
no installation process was active. Free space on the output drive was 68.24 GiB.

The study CLI currently prints its complete JSON report at termination. During a
run, authoritative progress comes from study-results.json, per-task status and
Tracker records, and decision receipts; terminal silence is not a task status.

The sequential campaign has now terminated after 13812.441 seconds of raw wall
time, including the confirmed machine sleep. All 24 financial tasks have retained
SUCCEEDED outcomes; the original outer ledger records 23 COMPLETED and one FAILED
bundle finalization. A separate financial-results.json explicitly records recovery
of variant_03, without modifying the original ledger or recomputing returns.
Three-worker parallel execution used the identical installed wheel, prepared
packages, inputs and standard output level. It completed in 3074.440890 seconds,
with 24 COMPLETED candidates and one independently NOT_COMPUTABLE invalid-window
attempt. Exact DataFrame comparison passed for every candidate's NAV, positions,
trades, rejections, actions and execution audit. The comparison explicitly selects
the recovered sequential financial ledger and the original parallel ledger.
The raw sequential/parallel elapsed ratio is not a valid speedup estimate because
the sequential campaign includes confirmed machine suspension.

The completed P19 surface contains all 25 declarations, including the invalid
window attempt. Existing FrozenObjective admission refuses selection on the
HISTORICAL_REUSE context. After merging origin/main at 89f37fa3, the targeted
component, historical admission, workload and Tracker regression group passed
33 tests in 31.62 seconds.

P19/P21 consumption completed for all 24 independent accounts over 1950 aligned
net-return observations. TCA fees reconcile with account-ledger fees within
floating-point precision (maximum absolute residual 9.095e-13); total fees across
these separate accounts are 109796.64462064514. These are not fees for a pooled
portfolio. Cross-strategy diagnostics retain DATA_LIMITED qualification.

The complete search ledger includes the invalid-window attempt without an
invented return column. Consequently, family DSR and PBO are NOT_COMPUTABLE:
"incomplete search ledger, unavailable candidate, missing/nonfinite return or
degenerate history". All 24 successful candidates have computable PSR and MinTRL;
these statistics do not establish independent prospective performance. The search
window remains HISTORICAL_REUSE.

The subsequent component regression passed 10 tests in 2.92 seconds, including
dynamic-budget risk scaling and cap-safe Decimal rounding. These fixes postdate
the measured wheel; its commit remains recorded separately above. Receipt-bridge
regression also passed five tests in 6.97 seconds, including preservation of
HISTORICAL_REUSE in the overfitting evaluation context.

## Frozen representative supplement

Before execution, variant_00 and variant_23 were frozen at installed commit
`a30b7c2ed6fd54ed0e86969f7c70d0b66a98b843`, runtime digest
`b187b8575805b0f7dc8fbcab19358ccb57769952c34e7eb0fd5f817c7ffe6133`.
Both arms used the same full historical panel, window, package releases and output
level. Neither arm uses model predictions. Sequential execution preceded two-worker
parallel execution; caches were not explicitly flushed, so this is an ordered
single-pair measurement rather than a randomized cold-cache experiment.

| Workers | Wall seconds | Sampled simultaneous process-tree peak RSS bytes | Samples |
|---|---:|---:|---:|
| 1 | 612.415749 | 512364544 | 2224 |
| 2 | 384.649487 | 1167503360 | 1391 |

The elapsed ratio is approximately 1.592 for this two-candidate subset only, not
for the complete 24-candidate family. Both measurement commands exited zero.
RSS is the sum over simultaneously observed descendants, sampled every 0.25
seconds, not a sum of individual process high-water marks. Later arithmetic and
prediction fixes use separately recorded wheel identities. No artificial delay
or shared-memory performance rewrite was introduced.

TODO: Record artifact sizes and attach representative financial comparison outcome.
All 24 retained sequential and parallel checkpoints compare exactly, each with
2011 committed decisions and a distinct candidate replay identity. The final
installed diagnostic wheel at 4dad7409b5451335396848f28ecc54230073b89f consumed
all 24 accounts and preserved HISTORICAL_REUSE in the overfitting context.
Original evaluation source kind is retained separately from TCA source category;
the corresponding five-test regression passed in 8.32 seconds. Preserve
original failed campaign records and recover only missing packaging, without
recomputing successful replay.
