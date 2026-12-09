# Storage and maintenance efficiency

Baseline: merged R08/R10 contracts at `d962206a7133f44d96b25ddf0861e1e3979b2ca7`. Measurements use the unchanged storage/deployment implementations in the R10 checkout for the before side; its exact revision is recorded in each raw result. All inputs are isolated SQLite fixtures and fake venue state.

## Dispositions

| Item | Change and preserved boundary |
| --- | --- |
| E-002 | Compressed backup reporting reuses validation already performed by the private `snapshot_view`. A drill consumes that same expansion by rename publication; restored-target inspection remains independent. A full-content fence after report construction rejects mutation before the view is consumed. Public state inspection remains a complete deep check. Creation-source, transferred-copy and retention verification remain independent. |
| E-003 | Control and health publication reuse the same immediately preceding account/consumer and `worker_metrics` projection. There is no cross-round cache, telemetry interval change, heartbeat rewrite or health-write suppression. Storage inventory still executes once per health publication. |
| E-004 | The existing hourly complete deep-verification cycle is retained. No contract authorizes a longer independent deep-verification interval. Actual content checking and new-copy validation are unchanged; same-call duplicate backup-manifest validation in compressed recovery views is removed. TODO: separating repeated hourly deep verification from content-digest patrol requires an explicitly authorized deep-verification interval; no persistent verification cache or longer interval is introduced here. |
| E-005 | Empty inbox skips the delegated Python cycle and heavy package/adapter imports. An existing deployment database is still read for READY_RESTART, so an empty inbox does not suppress a pending restart or recovery. No new service or systemd.path. See [deployment details](e005.md). |
| C-004 | Compression hashes uncompressed bytes while feeding gzip, rather than independently rereading the same private frozen input. Its post-write stored-content digest is reused when constructing that operation's compression inventory. Later receiver/expansion verification and the post-report mutation fence remain independent. No global hash-helper or source/sample framing changes. |
| Workspace capacity | The reproduced failure is an obsolete two-expanded-tree expectation: compressed restore now renames its single private expansion into the destination. The test reserves one expansion plus the existing margin, proves required−1 rejection before TemporaryDirectory creation, and proves exact-budget success. No disk-capacity increase or production threshold change. |
| E-009 encoding memo | A 1,000-turn fixed-live-set reproduction retained 1,000 order and 1,000 confirmation fragments. Removed identities are now evicted from recomputable encoding memos; rollback invalidates those memos. Active-state cardinality is not given an arbitrary new limit. `_record_cache` remains persistence bookkeeping, with its existing transaction invalidation/reload semantics. |
| Historical generations | Deferred: retained, with no new reference-tracking machinery. |

## Correctness boundaries

`inspect_state_snapshot` still performs SQLite integrity and manifest verification before constructing its semantic report. Only the internal verified-view path uses the report-only helper. A compressed drill has one independently verified source view and one independently inspected restore target. Corrupt gzip, digest-consistent invalid SQLite, manifest/inventory changes and restore-target corruption remain rejection cases. A deliberately mutated view after semantic reporting is rejected by its full-content fence. Existing maintenance timeout, interruption cleanup, Owner restart and health-notification budgets are unchanged.

The production target remains Azure Standard B2ats v2, 2 vCPU / 1 GiB, Ubuntu 24.04 x64, with Binance, Alpaca and public components sharing the machine. The 20,000,000,000-byte sustained local free-space objective is not converted into an additional trading stop condition. No historical generation, production backup or cloud resource is removed.

## Measurement method

`measure_storage.py` accepts a source checkout and a shared prepared fixture. Its 16-MiB seeded BLOB padding is stored in an additional runtime table; both sides read exactly the same published backup and source databases. It records gzip expansions, actual `_integrity` invocations, instrumented binary `Path.open` stream read/write bytes, process OS I/O counters, CPU/wall time, process peak RSS, checkpoint-sampled PSS on Linux, and checkpoint-sampled simultaneous workspace file bytes. OS I/O counters include SQLite native I/O and measurement overhead; Linux `rchar/wchar` are logical syscall bytes while `read_bytes/write_bytes` reflect storage accounting. The raw `python_read_bytes`/`python_write_bytes` fields count instrumented `Path.open` streams, excluding native SQLite and gzip's internally opened input streams; OS counters include those reads. CPU/wall measurements include the measurement hooks at integrity boundaries. RSS is the process lifetime high-water mark; PSS and workspace maxima are explicitly sampled, not continuous high-water marks.

The memo phase checks byte-for-byte canonical serialization through 1,000 identity replacements and records live cardinality, retained fragments and their encoded byte lengths. `measure_deployment.py` records five fresh parent-process starts and delegated interpreter starts; runuser is replaced only with an ordinary same-user subprocess over the isolated fixture. No system unit or production service is touched.

Raw before/after JSON files preserve Windows and Linux measurements. These fixture measurements characterize the changed paths, not total simultaneous VM capacity.

## Observed results

The shared Linux fixture contains 16,804,999 stored bytes and expands to 16,921,056 bytes across four databases. Actual available workspace was 1,022,771,933,184 bytes before the baseline run; the Windows fixture filesystem had approximately 92.2 GB free. The original capacity assertion fails on both filesystems, so this is not a filesystem-capacity difference. The measured single-tree budget is 285,356,512 bytes including the unchanged 256-MiB margin. The sampled drill workspace peak is 16,921,171 bytes, including its quarantine marker; there is no second simultaneously live SQLite tree. The old two-tree test's synthetic capacity is sufficient for the actual algorithm.

| Linux operation / metric | Before | After |
| --- | ---: | ---: |
| Verify SQLite integrity calls | 8 | 4 |
| Drill gzip expansions | 2 | 1 |
| Drill SQLite integrity calls | 16 | 8 |
| Drill Python write bytes | 33,842,112 | 16,921,056 |
| Drill OS logical read bytes (`rchar`) | 135,304,496 | 84,696,650 |
| Drill OS logical write bytes (`wchar`) | 33,842,420 | 16,921,364 |
| Drill CPU seconds | 0.088703 | 0.053533 |
| Drill elapsed seconds | 0.139478 | 0.095408 |
| Drill process peak RSS bytes | 41,148,416 | 41,054,208 |
| Drill checkpoint-sampled peak PSS bytes | 33,696,768 | 32,262,144 |
| Create Python read bytes | 67,447,288 | 33,723,972 |
| Create OS logical read bytes (`rchar`) | 118,297,236 | 84,573,913 |
| Create source/copy integrity calls | 8 | 8 |

Standalone verification moves some reads from SQLite validation into the explicit post-report content fence: Python read bytes rise from 16,806,682 to 33,729,308, while total OS logical reads remain approximately 67.6 MB. This boundary is deliberately retained rather than claiming that every individual read counter decreases. Physical `read_bytes` depends on page-cache residency and baseline-first ordering; the raw counters distinguish that from logical work.

For 1,000 identity replacements with one live order and one live confirmation, retained memo entries change from 1,000 + 1,000 to 1 + 1; encoded fragment characters change from 1,134,780 to 1,135 (the fixture fragments are ASCII, so these are also encoded bytes). Canonical serialization is compared on every turn. Funding metadata mutation and all three memo categories are covered by the lifecycle regression. No active history or persistence bookkeeping is discarded.

Five empty-inbox Linux invocations retain five parent starts but reduce delegated cold Python starts from five to zero. Median total cold latency changes from 2.044313 s to 0.333938 s. Windows records the same child-count reduction, with median 0.858304 s to 0.210584 s. These timings include the local interpreter/import environment and fake same-user delegation, not systemd or production scheduling latency.

`measure_supervisor.py` records twelve real fixture report callbacks (ten steady, two paused/stale), with per-round CPU, OS I/O and process peak RSS on both platforms and sampled PSS on Linux. Each callback reduces account/consumer and worker-metrics projections from two to one; storage inventory and health publication remain at one per callback. Including startup/final publication, Linux consumer projections change from 26 to 13 and worker-metrics projections from 27 to 14, while storage inventories and health writes both remain 14. Standalone health reads acquire fresh projections. The focused correctness test verifies elapsed account age, cleared stale values, pause/fault propagation and final EXITED publication.

## Regression and review

The Windows integrated matrix completed with **474 passed, 7 skipped** (`tests-windows.txt`); the skips cover POSIX inherited readiness sockets and Linux datagram diagnostics. The final Windows boundary run completed with **15 passed** (`tests-final-boundaries-windows.txt`). The Linux matrix completed with **129 passed** (`tests-linux.txt`), including opt-in isolated transient-systemd interruption and Owner recovery tests.

The Linux matrix used `PYTHONPATH=src FACTORLAB_TEST_SYSTEMD=1 python -m pytest -q` over:

```text
tests/integrations/test_audit_r06d_backup.py
tests/integrations/test_demo_cloud_storage.py
tests/integrations/test_demo_cloud_backup.py
tests/integrations/test_demo_cloud_backup_systemd.py
tests/integrations/test_disaster_recovery.py
tests/integrations/test_offsite_backup.py
tests/integrations/test_azure_strategy_deploy_e005.py
tests/integrations/test_demo_grid_supervisor_e003.py
tests/trading/test_encoding_memo_lifecycle.py
tests/trading/test_incremental_paper_storage.py
tests/trading/test_sqlite_diagnostics.py
```

[Independent correctness review](REVIEW.md) found no verified introduced defects. The original capacity failure is preserved in `baseline-tests-windows.txt` and `baseline-capacity-linux.txt`; both reproduce the obsolete two-tree assertion before its correction.

## Reproduction

Use independent source checkouts for `BEFORE` and `AFTER`; `BEFORE` in the raw run is commit `8540b2569586f18ba87c945d66ca75895044bc9a`. `AFTER` is the submitted working-tree change based on `d962206a`. Linux fixtures must be on a filesystem supporting the private ownership/mode contract, for example a new directory under `/var/tmp`; the same prepared fixture is passed to both sides.

```sh
python "$AFTER/docs/validation/audit-r06-d/measure_storage.py" \
  --source-root "$BEFORE" --revision 8540b2569586f18ba87c945d66ca75895044bc9a \
  --fixture "$FIXTURE" --prepare --output storage-before.json
python "$AFTER/docs/validation/audit-r06-d/measure_storage.py" \
  --source-root "$AFTER" --revision d962206a7133f44d96b25ddf0861e1e3979b2ca7 \
  --fixture "$FIXTURE" --output storage-after.json
python "$AFTER/docs/validation/audit-r06-d/measure_deployment.py" \
  --source-root "$BEFORE" --output deployment-before.json
python "$AFTER/docs/validation/audit-r06-d/measure_deployment.py" \
  --source-root "$AFTER" --output deployment-after.json
R06D_SOURCE_ROOT="$BEFORE" R06D_OUTPUT="$PWD/supervisor-before.json" \
  python -m pytest -q "$AFTER/docs/validation/audit-r06-d/measure_supervisor.py"
R06D_SOURCE_ROOT="$AFTER" R06D_OUTPUT="$PWD/supervisor-after.json" \
  python -m pytest -q "$AFTER/docs/validation/audit-r06-d/measure_supervisor.py"
```

The Windows storage fixture contains the same database structure and padding scale as Linux; random runtime identities are generated once per platform, not assumed identical between operating systems. Within each platform, both measurements use the identical immutable fixture.
