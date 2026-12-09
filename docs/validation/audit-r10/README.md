# AUDIT-R10 — production efficiency and operations

Date: 2026-12-09. Baseline: `0fbbd4e8d78c810c9cd4357ecaf0f60a86bd2857`, including R02 and R04. The changes reduce repeated decoding/scanning and unnecessary imports while preserving transaction durability, historical evidence and independent backup verification.

## Seven finding dispositions

| Finding | Disposition | Evidence |
| --- | --- | --- |
| AUD-E-001 | Implemented streaming report input and counters; existing oneshot policy retained. No unsupported resident hard limits. | [Report experiment](e001.md) |
| AUD-E-007 | Implemented reverse-block capacity baseline reader and pruned database discovery. No WAL/timeout changes. | [Reader measurements and edge cases](e007-e009-e010-h009.md#e-007) |
| AUD-E-008 | Implemented transactional incremental daily statistics, legacy catch-up/rebuild and immutable receipt-set references. No historical deletion. | [Statistics and storage experiment](e008.md) |
| AUD-E-009 | Implemented bounded client diagnostic retention and explicit complete acceptance capture. Daily generation deletion is deferred: active/persisted references are not proven absent. Encoding memo changes await the shared transaction integration prerequisite; persistence bookkeeping is unchanged. | [Growth experiment and deferred subparts](e007-e009-e010-h009.md#e-009) |
| AUD-E-010 | Implemented timezone/numerical-preimport separation; real numerical and calendar requirements retain numerical preparation. Guard remains enforced. | [Import experiment](e007-e009-e010-h009.md#e-010) |
| AUD-H-006 | Implemented one readiness/completion deadline and coordinated parent/recovery budgets. Verified isolated parent termination, Owner recovery and retention interruption. | [Recovery experiment](h006.md) |
| AUD-H-009 | Implemented next-month POST quota scheduling; clarified maintenance downtime and updated stale capacity claims. PID/cgroup boundary unchanged. | [Notification contract](e007-e009-e010-h009.md#h-009) |

Machine-readable dispositions are in `dispositions.json`. Deferred E-009 subparts have TODOs in the corresponding evidence document rather than unsafe eviction paths. Trading `storage.py`, Alpaca `cloud_runtime.py` and `portfolio_execution.py` are unchanged. The transaction work is tracked separately in PR #412; its unmerged state is not treated as permission to integrate shared-file changes.

## Measured effects

| Path and fixture | Before | After |
| --- | --- | --- |
| Daily report, 100k samples + 100k alerts, Windows peak RSS | 388,313,088 bytes | 64,008,192 bytes |
| Daily report CPU / bytes read | 2.03125 s / 222,244,532 bytes | 1.8125 s / 222,244,532 bytes |
| Capacity baseline, 100 reads of 8.27 MB, reader bytes | 827,289,000 | 6,553,600 |
| Capacity baseline Linux median elapsed, 100 reads | 0.816228 s | 0.002653 s |
| TradFi fixed 100 tasks, 2,880 samples, instrumented Windows CPU / DB | 550.734375 s / 94,580,736 bytes | 25.859375 s / 1,142,784 bytes |
| TradFi growing tasks, instrumented Windows CPU / DB | 127.656250 s / 24,756,224 bytes | 24.312500 s / 1,511,424 bytes |
| TradFi fixed / growing tasks, instrumented Linux CPU | 82.672608 / 21.211672 s | 8.760522 / 6.509839 s |
| Market diagnostics, 100k requests, Linux ending RSS / retained records | 170,790,912 bytes / 100,000 | 26,681,344 bytes / 256 |
| Stdlib New York worker, Windows median guarded preparation | 1.027742 s | 0.137885 s |
| Same Linux diagnostic, first-run RSS / PSS | 111,792,128 / 102,965,248 bytes | 30,728,192 / 22,798,336 bytes |

Baseline and changed results are compared against the same fixture. Full daily reports are equal; incremental summaries match raw-sample aggregation, including after restart/rebuild. TradFi SQL statement count increases while scanned VM work and stored duplication fall; memory is not claimed as that optimization's main benefit. Diagnostic steady-state RSS is sampled at 10k, 50k and 100k requests. Backup correctness consumes bounded time rather than claiming a CPU optimization: the real 0.5-second readiness deadline completed timeout cleanup in 0.501572 seconds.

These experiments do not establish simultaneous Azure capacity. Windows RSS is not Ubuntu PSS; Linux WSL is an isolated behavioral/resource comparison, not a measurement of the production VM. Python 3.14 Windows tests cover the supported interpreter; Linux Python 3.12.3 tests exercise signals, systemd and the affected import/SQLite paths. Historical occupied swap does not establish current swap activity, and independent historical service peaks are not added.

The existing 2 vCPU / 1 GiB Ubuntu execution target, one-minute minimum strategy cycle and US$2.50/month / US$30/year health budget remain unchanged. No VM upgrade, cloud resource/permission change, production notification, historical data deletion or deployment occurs.

## Regressions and review

The integrated Python 3.14 Windows matrix passed **258 tests, 2 skipped, in 91.88 seconds**. Skips were Linux `/proc` accounting and the POSIX inherited-socket deadline test. Linux backup/systemd + periodic snapshot + capacity selection passed **40 tests**; the subsequent systemd selection including the added real socket deadline passed **9 tests**, including TERM/KILL Owner recovery. The final Windows calendar/timezone selection passed **4 tests** (15.83 seconds), including calendar-only imports, DST and restart. The Linux worker/observation/market-data selection passed **44 tests, 1 skipped** (80.02 seconds); the skip is the Windows Python 3.14 native-call audit test.

The integrated Windows command selected:

```sh
python -m pytest -q tests/test_runtime_capacity.py tests/integrations/test_demo_cloud_monitor.py tests/integrations/test_tradfi_cloud.py tests/integrations/test_tradfi_tasks.py tests/integrations/test_alpaca_market_data.py tests/test_worker_resource_receipts.py tests/integrations/test_p10_02_lightweight_arm64.py tests/integrations/test_demo_cloud_backup.py tests/integrations/test_demo_cloud_backup_systemd.py tests/integrations/test_periodic_snapshot.py tests/integrations/test_alpaca_disaster_recovery.py tests/integrations/test_app_health_email.py tests/integrations/test_app_health_publication.py
```

Two independent read-only reviews covered resource readers/backup deadlines and observation/notification/worker/report changes. Neither reported a confirmed introduced correctness defect. A focused follow-up review of calendar-only dependency detection also found no concrete issue.

An exploratory storage regression, `test_gzip_expansion_and_restore_peak_budget_before_temporary_creation`, failed because insufficient workspace capacity was not rejected. Its storage path is unchanged and outside this round's explicit verification/decompression scope. TODO: investigate the workspace capacity rejection in its storage remediation scope; this failure is not counted as a passing R10 test.

See the individual evidence documents for fixture construction, instrumentation, SQL/query counts, interruption injections, platform details and reproduction commands. No research/model-training workload is run on the production VM, and no P23 disaster drill or notification acceptance is repeated.
