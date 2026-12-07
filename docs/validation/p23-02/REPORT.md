# P23-02 heterogeneous research dispatch

## Installed acceptance — 2026-12-07

Numerical acceptance used the commit-pinned wheel built from
`305bd1262fa1cd6bb79cbabaa4dc6b78212ce1f6`, installed independently of the source
checkout. Local execution used Windows CPython 3.13.9; Colab CPU used Linux
CPython 3.13.18. The controller used the official google-colab-cli 0.8.0 in a
finite WSL/systemd job. No GPU execution is claimed.

Historical QQQ simple returns came from the existing historical market input.
Both placements used input SHA-256
`f59036d1921d1e2cb4d4e05fc5b8912ca9e40b3ad28e0a5f4a8b27316311a26a`.
Each serial/parallel pair used the same manifest, wheel, per-task seeds, batch
size 4096 and 252 simulation steps. The local seed was 2718 and cloud seed 1729.
Equality is checked between serial and parallel results for each placement,
not between independent seeds or different numerical environments.

| Pair | Local paths | Cloud paths | Serial seconds | Parallel seconds | Serial / parallel |
| --- | ---: | ---: | ---: | ---: | ---: |
| Initial | 5,000,000 | 5,000,000 | 309.1235 | 209.6407 | 1.4745 |
| Compute-overlap | 15,000,000 | 5,000,000 | 456.2444 | 336.2731 | 1.3568 |

All terminal-value and maximum-drawdown arrays were exactly equal between
serial and parallel execution at each placement. Both tasks and all declared
outputs completed and were collected. These are single-pair end-to-end
observations, including startup, installation, transfers and collection, not
steady-state throughput estimates.

In the initial pair, local computation finished before cloud computation began;
its overlap was local computation against cloud setup. In the second parallel
pair, immutable task receipts recorded these UTC windows:

- Local: 09:51:25.246450–09:54:42.868884.
- Cloud: 09:52:32.733525–09:55:11.681494.

Their task execution windows overlap by 130.1354 seconds. Sampled local worker
CPU time was 188.4063 seconds over 197.3927 wall seconds; cloud worker CPU time
was 156.81 seconds over 158.8587 wall seconds. Sampled peak process-tree RSS was
623,349,760 bytes locally and 346,578,944 bytes remotely. These are sampled
measurements, not enforced host-memory limits. Loaded BLAS pools were restricted
to one thread. Task deadlines and process-tree termination remained enforced.

## Recovery and failure evidence

An installed historical-bootstrap batch was forcibly terminated after five
seconds. Its original start receipt remained byte-identical. Recovery retained
the orphan start, created `first-attempt-2`, and completed both tasks in 30.7617
seconds. A second recovery created zero additional receipts. A completed real
mixed dispatch was also successfully resumed after collection.

Offline failure injection covers independent local/cloud failure, refused local
admission, controller cleanup without numerical results, partial staging,
interrupted extraction, original-bundle cloud retry, immutable attempt reuse,
input identity changes, and unsettled cumulative-budget refusal. The combined
research/dispatch/numerical regression run passed 347 tests before the measured
controller-memory adjustment; the controller suite was rerun for that adjustment.
Independent review identified and verified fixes to cancellation, staging,
controller-success interpretation, resume deadlines and uncertain launch identity.

A historical StrategyPackage replay was rejected because its component runtime
identity differs from the current wheel. Its evidence was not regenerated to
change qualification; bootstrap historical inputs supplied the successful
numerical acceptance instead.

## Controller resource and cloud accounting observations

One real transfer failed through the inherited proxy. Runtime data connections
subsequently used a runtime-domain-only direct route while control/authentication
traffic retained its existing route. Another numerical run succeeded but result
collection exceeded the original 256 MiB controller group limit. The official
CLI buffers base64 JSON and decoded bytes simultaneously. The controller group
limit was raised to 1 GiB, retaining zero swap, CPU quota and lifecycle deadline.
Successful collection measured approximately 380.5 MiB group peak memory.

All six allocated jobs, including failed setup/collection attempts, were released
and settled. Cumulative conservative campaign charges were 0.06 CU; no unsettled
allocation remained. Charges retain observed account deltas separately from
elapsed-rate estimates and display-rounding allowance. Cloud CPU allocation
reported 0.08 CU/hour. No additional cloud computation was needed after the
compute-overlap pair. Financial qualification remains that of the original
receipts; numerical equality does not promote it.
