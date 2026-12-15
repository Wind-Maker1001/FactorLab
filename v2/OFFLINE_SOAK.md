# Offline dual-market soak

Use Python 3.11+ with matching FactorLab V2 core and policies installed, or put the core `v2/src` and `v2/policies` directories on PYTHONPATH. No research packages, market connections, credentials or deployment required. The destination must not exist. From the tool directory, for 24 hours of minute slots:

```text
python -B offline_soak.py T:/TEMP/dual-day-01 --slots 1440 --interval 60 --recover-every 60
python -B -m unittest discover -s ../policies/tests -p test_offline_soak.py
```

The first slot runs immediately; 1440 slots span 1439 minutes between first and last scheduled starts. `--interval` is wall-clock seconds. Each slot advances synthetic UTC by one minute from 2025-01-01 regardless of acceleration. Stock and perpetual use different deterministic cycling prices, volume five and daily synthetic variance forecasts, not actual exchange calendars. This follows the asyncio absolute-deadline pattern in `tools/soak.py`. One event loop serializes both markets through `fl2.execution.execute`, `fl2policies.decide` and local SQLite `Venue`. The output directory isolates four databases; `Book` owns each journal's writer lock. Never reuse a live or prior run directory.

`environment.json` captures runtime, versions, synthetic clock and strategy settings. `samples.jsonl` is line-buffered. Each sample records slot, wall UTC, synthetic time, start lateness, skipped slots since the last sample, per-market fills, NAV and timing. Expired slots are skipped, not replayed in bursts. Sample seconds include both accounts and any periodic recovery/checkpoint, excluding the sample log write. Overruns count completions later than the next deadline, not the number of skipped slots. `summary.json` adds trailing misses, fill counts, maxima, recovery count and elapsed seconds including final verification. On failure inspect the last JSONL records and process exit status.

Every `--recover-every` executed samples, close both accounts and venues, run `execution.recover` at the last synthetic tick, reopen and compare both returned snapshots and complete persisted account state against the pre-close state. Only then checkpoint, so the next recovery exercises the journal tail. A partial final interval is verified at shutdown. Recovery rows record per-account equality and elapsed seconds; a mismatch aborts. This covers orderly reopen and replay, not forced process death, remote reconciliation, live market timing or target hardware capacity.
