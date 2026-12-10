# Runtime logs and alert governance

## Observed defects and changes

The 2026-12-05 audit used main `efa1f1b4` and read-only production observations.

- Binance's health evaluator used the five-second execution evidence age for both instantaneous admission and operational monitoring. The monitor counted `ready=False` as a sustained health failure; the application publisher promoted an otherwise healthy admission pause to major `READINESS_BLOCKED`. Separate operational projections now use the existing 90-second observation bound. Original admission fields, positions suppression, UNKNOWN protection and dispatch rules retain their five-second semantics. Consumers without the new fields retain their previous interpretation.
- The runtime accepted a direct worker child in the unit's cgroup, while the monitor and protection-stop publisher required MainPID equality. They now consume the runtime's verified ownership result.
- `append_bounded_jsonl` could retain a single record larger than its entire budget. Appends and journal imports now reject such a record before replacing history. Existing history is preserved; no silent truncation substitutes for the original diagnostic. The append age fast path no longer grants an extra hour.
- At the byte ceiling, every append rewrote virtually the whole JSONL file. Compaction now reclaims approximately 10% headroom. No segmented store, collector or database is introduced.
- Daily reports previously retained a count of dated files, not an actual time window, and had no byte ceiling. They now expire by date, reject individual JSON/Markdown representations over 256 KiB, and cap dated/latest report storage at 8 MiB.
- SQLite startup refusals exposed only `SQLITE_CORRUPT_OR_UNAVAILABLE` outside an optional diagnostic socket. The existing refusal event now retains SQLite's error name, extended error number, primary error number, exception type and failing Python operation. `SQLITE_ERROR` is not relabeled as confirmed corruption. SQL, frame locals and exception messages are excluded.
- Known safety refusals retain bounded cause codes for loss/trading budgets, exit reservations, risk latches, stale account evidence, order recovery and instance identity. Unknown safety text stays `UNCLASSIFIED_SAFETY_REFUSAL`, not an inferred diagnosis. GET-only refusal/recovery retains its legacy code plus the sanitized cause.
- Alpaca retains `RECONCILE_REQUIRED` and its original refusal conditions. Its existing `RiskDecision.limits_snapshot` now distinguishes uncertain orders, orders explicitly requiring reconciliation and unconfirmed account reconciliation. These are account protection causes, not new authority to retry or bypass a rejection.
- Public data acquisition retains `DataQualityError` and its existing messages, adding optional HTTP/transport/JSON causes. Kline shape and alignment failures have field/timestamp causes. No exception hierarchy replacement is involved.

## State interpretation

| Layer | Existing evidence and interpretation |
| --- | --- |
| L0 infrastructure | Capacity samples: memory, CPU/scheduler, filesystem, pressure and process resource facts. The 20,000,000,000-byte free-space objective remains independent of execution's emergency reserve. |
| L1 service | Current heartbeat, systemd state and verified worker identity; not inferred from trade permission. |
| L2 collection | Operational market freshness and collection error codes, separately from five-second market admission. |
| L3 account | Operational recovery evidence and age; actual recovery failures and UNKNOWN remain financial protections. |
| L4 strategy | Existing instance runtime states, checkpoints and decision watermarks; waiting for an event does not imply process exit. |
| L5 execution | Original `ready`, `execute_healthy`, `dispatch_eligible`, UNKNOWN and order lifecycle evidence. Operational health does not grant execution permission. |

Maintenance remains represented by existing backup/restore records, deployment receipts, offsite status and daily reports, not an execution readiness bit. Verified backup maintenance matching, failure/recovery counts, renotification, cooldown, severity escalation and independent financial alerts remain in the existing monitor state machine. Restart diagnostics distinguish evidence of an automatic systemd restart from an unexplained process-identity transition; identity change alone does not prove a crash or a deployment.

TODO: Generalize planned-deployment restart matching only when a deployment receipt can bind both observed process identities. The existing backup matcher is not evidence of a deployment. Do not whitelist restarts merely because they occur near a deployment timestamp.

The independent Alpaca execution-task publication contract is defined by `task_reconciliation` and `ALPACA_RECONCILE_REQUIRED` in [application health publication](application-health-publication.md). Account recovery does not replace task reconciliation or alter the adapter's admission decision. Whether a deployed release includes that contract must be established from its revision and operational evidence.

## Production measurements

This section and the local regression/resource experiment record the 2026-12-05 audit, not a current deployment inventory. Current installation/resource conditions are maintained in the [execution guide](execution-lightweight-install.md); effective production configuration must be read from the actual release and units.

Measurements below were collected on the primary VM, where Binance, Alpaca and TradFi run together. Units have different effective source revisions: Execute uses the `tradfi-sqlite-snapshot` production source, health the `tradfi-health-worker` source, daily reporting `binance-state-storage-31dd310f`, and TradFi the joint-owner-timing source. Alpaca's command revision is `0e10f13a98041b7838d89bd208f95cd20cf72fca`. Repository defaults are not assumed to be installed production behavior.

| Measurement | Observed value |
| --- | ---: |
| Root filesystem available | 26,179,743,744 bytes |
| Host RAM / available RAM | 930,168,832 / 515,002,368 bytes |
| Swap used | 598,822,912 bytes |
| Persistent journal allocation | 424,472,576 bytes |
| `/var/log` total | 1,108,389,888 bytes |
| Current syslog / previous compressed syslog | 487,284,185 / 167,758,868 bytes |
| Monitoring directory / daily reports | 52,629,504 / 434,176 bytes |
| Health JSONL | 50,331,334 bytes, 7,954 observations |
| Health payload growth over retained observations | approximately 8,924,531 bytes/day |
| Alert JSONL / observed growth | 1,848,385 bytes / approximately 145,201 bytes/day |
| Execute journal messages during one hour | 1,531 records, 57,751 message bytes, excluding journal metadata |
| TradFi observation database / WAL | 142,876,672 / 4,148,872 bytes |
| Recent complete-day TradFi sample payloads | approximately 13.7–14.2 MB/day |
| Active Alpaca market-stream database | 5,500,928 bytes, plus 2,249,552-byte WAL |
| Historical quarantined Alpaca market-stream database | 842,977,280 bytes |

The current health byte cap covers approximately 5.64 days at the measured payload rate, not eight complete days. Headroom compaction temporarily retains less. The one-hour Execute volume cannot explain the historical syslog volume on its own; no historical root cause is inferred from that measurement.

The TradFi database is forward-observation research evidence and is not placed under ordinary log deletion. Its daily files are small evidence summaries. Historical quarantined Alpaca state, financial databases, ledgers, recovery evidence, frozen inputs and checkpoints are likewise preserved. TODO: Verify a coherent backup/restore policy covering the external TradFi observation root before introducing any evidence expiry; observing that backup maintenance stops its unit does not prove that its separate root is included.

## Capacity and duplicate routing

Existing effective journald settings are retained: persistent 512 MiB, 32 MiB individual files, 14-day maximum age, one-day file cycle, runtime journal 32 MiB. Health remains 48 MiB/eight days, alerts 2 MiB/14 days, capacity 8 MiB/eight days; daily reports are eight MiB/14 days. Worker receipts retain their existing eight MiB/eight days. These ordinary stores total roughly 618 MiB at their configured ceilings, before small state/metadata and filesystem overhead. Capacity and time limits both apply: a time window is not guaranteed under a byte cap. Atomic compaction temporarily requires space for both old and replacement files.

Production additionally forwards journals to active rsyslog. Its default syslog rule rotates weekly with four archives and no byte ceiling. The resulting duplicated/system log allocation already exceeds the one-GiB objective before monitoring files are added.

The supplied opt-in configuration avoids changing unrelated system/authentication logging:

1. Install `deploy/systemd/30-factorlab-journal-only.rsyslog.conf` as `/etc/rsyslog.d/30-factorlab-journal-only.conf`, before the distribution's `50-default.conf`.
2. Install `deploy/systemd/factorlab-journal-only.conf` as a drop-in only for the intended FactorLab runtime, health and maintenance units. Its exact `SyslogIdentifier=factorlab-journal-only` is the filter's selector; `_SYSTEMD_UNIT` continues to distinguish services in journald.
3. Validate the complete installed rsyslog configuration with `rsyslogd -N1` before a separately scheduled rollout. Existing historical syslog archives are not deleted by this configuration.

This audit prepares configuration only; production routing and trading services have not been restarted or changed. The standby node's installed routing and capacity were not sampled. The primary's measured total is not presented as meeting the target today.

## Local regression and resource experiment

The seven changed-path suites completed with **216 passed in 26.02 seconds** on Python 3.13. Existing pytest facilities cover operational pauses versus strict admission, true stale evidence, wrapped-worker ownership, UNKNOWN critical alerts, deduplication/recovery, startup refusal compatibility, SQLite cause sanitization, oversized records, strict age limits, interrupted atomic replacement and report age/byte limits. Only changed-path suites are used; CI configuration is unchanged.

A deterministic local full-cap experiment used a 48 MiB file and thirty 6,240-byte appends:

| Version | Compactions | Wall time | Final file bytes |
| --- | ---: | ---: | ---: |
| Before headroom | 30 | 14.973 s | 50,325,600 |
| With headroom | 1 | 0.281 s | 45,477,120 |

This measures local filesystem/CPU wall time, not Ubuntu VM CPU or RSS. It establishes the repeated-rewrite defect and verifies the small amortization change; it is not a new persistent benchmark framework. A production write-rate comparison awaits deployment.

## Dot and diagnosis

Dot continues to use the authenticated version-1 application health receipts described in [application health publication](application-health-publication.md). Mail remains a wake-up signal; retrieve and validate the current node/role/timestamp before acting. `READINESS_BLOCKED` without a major fault means inspect protection/admission, not assume service exit or readiness.

On the host, use the existing health/monitor/report commands with their effective state/source paths; use `journalctl -u <unit> -o cat` and current invocation identity for refusal diagnostics. SQLite causes are on `grid_start_refused`; the error number/name and operation allow investigation without exporting SQL or credentials. Use monitoring samples for operational history and the financial stores for order/account evidence, not syslog as a replacement ledger.
