# Deployment receipt state blocks

Deployment receipt storage uses database-local immutable state blocks. This is a
storage-format change, not a strategy-state migration or an economic-policy change.

## Compatibility and rollback

Updated readers accept both historical inline typed JSON and the versioned receipt
envelope. Older runtimes and SQL scripts that directly decode `result` do **not**
understand the envelope. Do not run an old executor against a converted database.
A rollback requires the retained old-format database/backup and the corresponding
runtime; replacing code alone is not a storage rollback. If execution has advanced
after cutover, an earlier backup cannot simply replace current financial state.

Checkpoints, rollback checkpoints, frozen inputs, execution outboxes, and account
journals retain their existing representations. Replicated account events carry
full original receipts, never database-local block references. Replay creates
blocks in the destination transaction.

## Offline conversion

Stop all writers before selecting the source. Preserve the complete old-format
backup and use a distinct destination on the same private filesystem:

```sh
python -m factorlab.strategies.deployment_storage_migration \
  /private/old/strategy-deployment.sqlite3 \
  /private/new/strategy-deployment.sqlite3 --batch-size 64
```

The source is opened read-only. The `.migrating` file is an unpublished work copy;
repeat the identical command after an interruption to resume committed batches.
Provision room for the full source-sized work copy and SQLite compaction, not just
the expected compact result. Do not give the work copy to an executor.

Publication follows full receipt/metadata comparison, compaction, rowid preservation
verification, and SQLite integrity checking. Repeating against a completed output
verifies equivalence rather than rewriting it. Treat the source as immutable until
conversion finishes.

For production, first deploy compatible readers to all consumers, stop writers,
retain a coherent eight-database rollback snapshot, convert a separate copy, and
complete the normal backup/restore and recovery checks. Replace the deployment
file only during the stopped interval, with no stale WAL/SHM sidecars. Restart with
the compatible runtime and verify original owner, risk state, pending work, and
watermarks before any separately authorized execution. Conversion itself does not
authorize account access or trading.

## Identity and resource behavior

Block identities hash the uncompressed canonical typed-JSON field content, not its
compressed bytes. Existing block content is compared before reuse. Block references
and decision rows commit together. The decoder materializes the original values;
financial identity functions continue operating on those values.

The 4 KiB candidate threshold avoids content addressing tiny state fields. A field
stays inline unless compression saves more than the reference allowance. There is
no process-lifetime block cache. Backup integrity checks validate block hashes and
reference closure in addition to SQLite integrity.

## Offline snapshot measurements

A retained four-instance snapshot contained 6,485 deployment receipts. Full-field
comparison after conversion preserved every receipt, its rowid and financial
identity, and all other deployment metadata. Both complete backup/restore runs
also preserved the 99,539 rows in the other seven databases.

| Measurement | Inline receipts | Shared state blocks |
| --- | ---: | ---: |
| Deployment database | 2,457,788,416 B | 174,424,064 B |
| Complete eight-database compressed backup | 518,428,661 B | 76,228,781 B |
| Complete backup | 61.36 s | 22.10 s |
| Complete restore | 30.37 s | 11.84 s |
| Four-instance deployment startup recovery | 0.210 s | 0.180 s |

These are formal-format results, not the smaller compressed-envelope prototype.
The converted database contains 1,777 blocks totaling 30,673,846 compressed bytes.
The one-time conversion took 450.78 s. The backup/restore and receipt-validation
workload ran with two logical CPUs and a 1 GiB Windows job memory limit; peak
process RSS was 126,218,240 B. Startup comparison used independently restored
copies and compared all four recovery snapshots and outstanding receipts exactly.
Startup timings measure local deployment recovery, not exchange reconciliation or
end-to-end host readiness.

Historical space reclamation is not a forecast of future growth. New growth
also depends on how often large state fields actually change. Funding Carry's
bounded rolling history was repeatedly embedded in retained receipts; sharing
removes repeated content without truncating that history. Historical receipt
reading can cost more because referenced blocks must be read, decompressed and
verified; the 1,511-receipt Funding Carry group took 27.66 s inline and 32.11 s
with blocks in this run.

Paired inference exercised all 12 retained package versions across four instances,
using 39 consecutive predecessor/event vectors. Original-storage and migrated-storage
inference matched exactly for every vector. Funding Carry used each package's
frozen research sources with the package's source-fingerprint checks enabled.
The two-CPU/1-GiB replay process peaked at 193,310,720 B RSS. Some historical Grid
receipts contain checkpoint version 4 while the current runtime emits version 5;
paired inference equivalence does not imply that a newer runtime reproduces those
historical receipt bytes. Full migration verification separately compares every
stored receipt without changing those versions.

### Actual chronological write workload

Persisting all 6,485 original receipts once, in original rowid order, into fresh
receipt-only databases produced 2,444,193,792 B inline versus 164,282,368 B with
blocks. These exclude the deployment metadata included in the full migration
above. Each decision used a synchronous-FULL SQLite transaction. The following
figures include serialization and durable receipt persistence, not inference or
exchange execution. Growth is allocated by SQLite page-count changes during the
interleaved workload; small groups are sensitive to page allocation boundaries.
Package identifiers are abbreviated to eight characters.

| Instance / package | Decisions | Old / new MB per 1,000 | Old / new median ms | Old / new p95 ms | Block reuse |
| --- | ---: | ---: | ---: | ---: | ---: |
| Grid one / 382d6364 | 1,110 | 4.39 / 8.49 | 4.26 / 11.06 | 6.96 / 15.68 | — |
| Grid two / c4d18084 | 1,110 | 8.44 / 8.43 | 4.28 / 11.08 | 6.30 / 15.78 | — |
| Grid one / 787db486 | 2 | 81.92 / 81.92 | 5.47 / 12.34 | 5.80 / 12.94 | — |
| Grid two / d0f0a500 | 2 | 67.58 / 67.58 | 5.88 / 13.18 | 6.61 / 13.22 | — |
| Grid one / 472fa750 | 56 | 132.24 / 118.05 | 7.35 / 14.33 | 19.91 / 30.84 | 94.5% |
| Grid two / 9f2b272e | 101 | 56.17 / 56.37 | 11.21 / 12.91 | 17.72 / 18.55 | 0% |
| Short / eb728835 | 29 | 12.57 / 12.57 | 4.18 / 10.71 | 6.96 / 15.59 | — |
| Short / c8ef691a | 17 | 13.73 / 13.73 | 4.14 / 11.19 | 7.38 / 14.44 | — |
| Short / 44268d88 | 2,394 | 16.26 / 16.37 | 9.96 / 11.05 | 14.18 / 15.26 | — |
| Funding Carry / 819be211 | 1,511 | 1,293.83 / 47.30 | 29.22 / 61.86 | 68.04 / 112.51 | 47.9% |
| Funding Carry / 1c3f1328 | 28 | 2,640.75 / 115.86 | 72.85 / 63.06 | 113.46 / 107.04 | 44.6% |
| Funding Carry / 8e0d5f75 | 125 | 2,784.82 / 147.03 | 72.78 / 66.93 | 92.17 / 118.42 | 46.8% |

MB uses decimal bytes. Reuse is one minus new blocks divided by references, not a
receipt-level hit rate. The workload used two logical CPUs and a 1 GiB job limit,
with 125,665,280 B peak process RSS and 230.84 CPU seconds across both modes.
These measurements show a storage/CPU tradeoff rather than a universal latency
improvement: some small-state packages gain no sharing benefit, and the largest
historical Funding Carry group has higher write latency despite much lower growth.
The observed sequence establishes growth reduction for these actual decisions;
future windows that change every time will have less reuse.
