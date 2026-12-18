# Offline soak evidence

Run `python -B soak_summary.py <stopped-run-directory>` or call `summarize(root)`. The standard-library reader emits JSON to stdout. It reads only workload-1 `environment.json`, `samples.jsonl` and the optional `summary.json`. Use a finished directory or a static copy of an interrupted run. No database access, account connections or workload execution are involved.

`environment` preserves the producer's versions, Python and platform information, configuration, synthetic clock and policy rules. The result is evidence about this synthetic stock/perpetual workload on that environment, not live trading capacity, broker availability or a production readiness verdict.

Each complete sample line represents one executed slot across both markets. The first slot index and subsequent gaps determine known misses, cross-checked with `missed`. A `complete` run requires the final summary to agree with observed counts, maxima, market fills, recovery cadence and final verification. Its remaining scheduled slots count as missed. Completion describes termination, not success against a latency target. A missing or incomplete summary yields `fragment`; remaining slots are `unobserved`, not assumed missed. A final unterminated JSONL record is excluded and flagged as truncated. Contradictory completion evidence or malformed interior samples raise errors.

Scheduled-to-completion seconds = logged `lateness + seconds` for each executed slot. This includes periodic verification and checkpointing inside a sample, not sample-log writes or separate shutdown verification. `overruns` counts values strictly above the configured interval. Missed slots are not assigned artificial latencies. P99 is the exact nearest-rank observation at ascending one-based rank ceil(0.99 n), with no interpolation. Equivalently it is descending zero-based rank floor(n/100). One pass retains at most floor(planned slots/100)+1 largest timings in a min-heap, not all JSON rows. An empty sample has null P99.

`recoveries` counts recorded checks, including a failed check written before its sample. `recovery_failures` counts discrepancies per market. `recovery_consistent` is null without checks, false on any observed discrepancy and true only for matching observed checks. A true value in a fragment does not establish final recovery.

For Host runs, `history_identity[market].status = consistent` means the logged simulation IDs agree. `history_prefix[market] = recorded` means the observations carry journal prefixes, not that this reader compared them with a database. Missing evidence leaves the corresponding field `unverified`. Even with `recovery_consistent = true`, these fields do not establish that a restored snapshot includes the latest controls from the source run.

## Workload 2 resource segments

With `resource_every` enabled, `summarize` adds `resource_segments` after checking the Host result against `summary.json`. Each segment reports changes from first to last complete record, sampled RSS maximum and process lifetime peak RSS separately. Average CPU is the process CPU delta divided by elapsed time (100% = one core, null for zero duration). Missing files, incomplete tails and missing end records yield fragments. Resource coverage is checked against dispatch and recovery indices; repeated samples cannot replace missing slots. For storage-aware segments, `before_recovery_records` is separate from `records`, `observed_peak_bytes` reports sampled maxima by component, and `after_close` includes the final resource log line for complete segments. Do not join restarted segments into an uninterrupted observation.

## Workload 2 account controls

Per market, `scheduled = actual + stopped + halted + missed + unobserved`. A same-slot `unknown` with a committed decision contributes to `actual` and `unknown_committed` once, including after recovery. Other `unknown` outcomes count as misses. `missed_by_reason` separates observed failures from `schedule_skipped`. Ordinary runs retain the compact schema; absent control counts are zero. The shared dispatch grid is unchanged.

A legacy completion must match the reconstructed old counts exactly. Logs containing `stopped` or `halted` cannot use that schema: an intentional block is not a missed slot.
