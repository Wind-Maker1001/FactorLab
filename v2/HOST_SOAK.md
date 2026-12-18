# Offline Host observation (workload 2)

Place `host_soak.py`, `offline_dispatch.py` and `soak_summary.py` beside the existing `offline_soak.py` in the core tools directory. Use the matching core and policies packages. From that directory:

```text
python -B host_soak.py NEW_DIRECTORY --slots 8 --interval 0.2 --recover-every 4
python -B soak_summary.py NEW_DIRECTORY
```

The first invocation creates a new isolated directory. To continue an interrupted run, repeat the original command with `--restart` and the **same total slots and configuration**. Completed directories, workload 1, missing databases, a torn JSONL tail or a recorded recovery discrepancy are not restart inputs. Before scheduling, each segment records per-market unlogged `decision_time`, pause state and strategy counters in its `start` record. The new monotonic schedule begins at the first unlogged slot or the latest such cursor, whichever is later; downtime is not simulated as missed wall deadlines. A matching durable decision time marks a replay; a fresh `unknown` retains its status even when the decision committed. Repeated restart evidence for the same market and slot counts once as `already_committed`, even if the first wake skips that slot or the entire remaining horizon. Skipped markets without a commit remain missed. A replayed slot has no reliable end-to-end latency: exclude it from both P99 and overruns; `timed_samples` counts observations used. Top-level `executed` counts logged dispatch samples, not recovered market decisions. Never start two drivers on one directory.

`environment.json` names the path `Host/Portfolio/dispatch`, workload version, core and policy versions, initial cash, instance versions and scenario settings. Each `start` record captures UTC, interpreter, platform and SQLite version. Workload 1 remains the separate Book/Venue path with its own reader; do not pool the timings. Neither workload measures production execution or broker availability.

The two serial Hosts each own one Portfolio journal and one simulated Exchange. Synthetic time advances 60 seconds per grid slot from 2025-01-01 UTC; `--interval` is the wall cadence in seconds (default 60). Perpetual is due every slot; stock is due at multiples of `--stock-every` (default 2). These are synthetic schedules, not exchange calendars. A and B share X; their targets start at two and one lots and oscillate by one every two callbacks. On each market's first due observation within `[--pause-at, --resume-at)` (defaults 2 and 6), A is paused; it resumes at the next observed due slot outside the window. B continues. Each sample records decision status, A's pause state, both private counters, decision time and NAV.

For each market `scheduled` counts due grid slots, `actual` counts committed decisions including `already_committed`, `paused` counts actual slots where A was paused, `stopped` and `halted` count intentional account blocks without a decision, `missed` counts other covered due slots without a decision, and `unobserved` counts the remaining due slots of a fragment. Top-level execution and misses refer to the shared dispatch grid. P99 uses the same exact nearest-rank calculation as workload 1 on logged start lag plus dispatch-to-completion time. Periodic reopen, comparison and checkpoint are timed inside their slot; final partial-interval verification is outside. The scheduler streams samples through the dispatch observer. Its explicit due calendar is materialized for the selected finite horizon.

Every `--recover-every` observed samples and after a partial final interval, close and reopen each Host. A successful segmented run is not uninterrupted observation evidence.

## Optional resource sampling

`--resource-every N` defaults to 0 (off). With positive N, keep `perf_execution.py` beside `host_soak.py` for `memory()` (Windows process counters or Linux `/proc/self/status`). For a short run use `python -B host_soak.py NEW_DIRECTORY --slots 11 --interval 0.25 --recover-every 4 --resource-every 3`.

Keep the same cadence on restart. Each segment writes a separate `resources-<segment>.jsonl` at start, every N observed dispatch samples, immediately before each recovery (`before_recovery`) and at normal end. An interrupted segment may lack an end record. Elapsed and process CPU seconds are relative to the segment sampler start; RSS is current and peak RSS covers the process lifetime, not just that segment. Neither measures whole-machine memory. SQLite bytes sum logical lengths of both markets’ pool and market databases and their present WAL and SHM files. The sampler also records `samples.jsonl` and all segment resource logs. `observed_storage_bytes` sums these with SQLite logical lengths. The end record includes a second storage reading after closing both hosts. These are not allocated disk blocks or a total directory size.

With sampling enabled, the read-only [summary](SOAK_SUMMARY.md) adds `resource_segments`. The run result and `summary.json` retain only the Host result.

## decision and recovery evidence

A dispatch slot and a committed market decision are different observations. A market with an online local Exchange but incomplete report delivery records `report_gap` if decision admission was blocked. Only an uncommitted gap contributes to `missed_by_reason.report_gap`. A new decision with a missing post-send receipt remains `decided`; a replay at the durable decision time is `already_committed` and never a new timing observation. A running replay attempts account recovery without asking for quotes or rerunning the strategy. Account controls still block dispatch. A quote connection failure on a new slot is `feed_disconnected`; an offline venue is `disconnected`.

The optional dispatch `report_gaps` list and sample market flag `report_gap` describe receipt lag independently of a committed decision. Market `report_gaps` counts affected samples, not missing reports. `recovery_incomplete` counts affected verification attempts by market, not missed decisions. The top-level `missed` remains a count of skipped scheduler slots.

Verification compares the reopened local pool against the pre-close snapshot **before** importing venue facts. Running accounts then recover normally; stopped or halted accounts only reconcile. A replay mismatch or position mismatch after synchronization is a failed recovery. An incomplete ordered prefix instead records `consistent: null` for the affected market and retains the sample. While verification is outstanding, `pending_report_gaps` identifies the markets and `recovery_consistent` is null unless an actual failure has occurred.

`report_gaps` includes local as well as external markets whose receipt cursor trails the report tail at dispatch, even when stopped. Verification can clear the outstanding gap without erasing that sample count. When a restart only verifies accounts, `last_obligations.time` is null (no synthetic slot); `observed_utc` records verification wall time in UTC seconds. Older records without this field provide no verification wall time.

A run ending with outstanding reports returns a fragment without publishing `summary.json`. Use `--restart` with the original workload configuration after delivery resumes. When all slots have already been sampled the restart only verifies the accounts. It never backfills decisions for missed slots. A subsequent successful verification clears the outstanding markets but retains the historical incomplete counts. A true recovery failure remains blocking.

## Between-slot snapshots

Keep `simulation_backup.py` alongside the observation tools. Add `--backup-every N` to snapshot the two pools and two markets after every N observed slots under `ROOT/backups/<slot index>` (default off). Keep backups with their trusted manifest. Digests detect mixed files, not replacement of an entire snapshot or rollback to an older valid one. Callbacks must tolerate replay.

To restore a trusted observation snapshot, use `--backup ROOT/backups/INDEX` with a **new** destination and matching configuration, not `--restart`. The snapshot supplies the original UTC scheduling origin; `--origin-utc` asserts that value in seconds rather than changing it. Restored decisions are baseline state, not newly timed decisions. Treat the restored observation as a separate run.

A restored Host uses the controls at the snapshot point. Later account stops or halts and instance pauses are absent. A pre-stop `RUNNING` snapshot can therefore dispatch simulated orders again, even with the same simulation ID, decision time and report cursor.

`--restart` instead checks each market against the identities and journal prefixes retained in the interrupted run before opening a writer. It rejects a shorter or divergent observed history but allows an unobserved suffix. Missing legacy evidence cannot establish continuity.

Keep the original journals and `samples.jsonl` together for in-place restart. A missing log prevents restart. An empty log can result from interruption before the first record and provides no history check. An older log covers only the prefixes it recorded. Rolling back both log and journals can therefore let a previously retired READY order send in the simulation. Use `--backup` for a separate historical run; neither mode authorizes external trading.
