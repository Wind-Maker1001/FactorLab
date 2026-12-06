# Installed-environment measurement

## Follow-up phase instrumentation

Replay now separates package verification, input preparation, loader, worker spawn, child-reported stages, decision roundtrips, causal event preparation, checkpoint publication, account execution and evaluation. Worker stage timings reuse the existing P18 resource receipts; they are nested measurements, not additive wall-time categories. The P18 capacity pool governs leases and cancellation, not persistent interpreters. A persistent research worker therefore requires a separate bounded equivalence experiment, not a hidden change to the production loader.

A source-tree comparison of the same Decimal-only external strategy, inputs, financial protocol and output level measured **47.797 s** with the default profile and **15.321 s** with the existing package `runtime_profile=lightweight` (**3.120×**). Both executed 32 isolated worker decisions. Exact DataFrame comparisons passed for NAV, trades, positions and rejections; decision payloads and states were equal. Package identities differ because the runtime profile is part of the manifest.

| Nested stage | Default (s) | Lightweight (s) |
| --- | ---: | ---: |
| Package verification | 0.00425 | 0.00445 |
| Input preparation | 0.06714 | 0.05563 |
| Loader | 1.65754 | 0.68446 |
| Worker process spawn | 0.23541 | 0.24870 |
| Worker dependency preparation | 32.16820 | 1.34496 |
| Worker strategy execution | 0.00842 | 0.00834 |
| Decision roundtrips | 45.44903 | 13.94530 |
| Checkpoint publication | 0.36608 | 0.36704 |
| Account execution | 0.19390 | 0.19587 |
| Evaluation | 0.03327 | 0.04142 |

Maximum isolated-worker peak memory fell from 94,932,992 to 33,382,400 bytes; host lifetime peaks were 156,557,312 and 157,409,280 bytes respectively. The principal measured cost was unnecessary dependency preparation, not strategy computation or account matching. This comparison reuses the existing explicit lightweight profile without changing worker isolation or the production default; it does not introduce a persistent interpreter. These are source-tree follow-up measurements, separate from the installed-wheel measurements below.

Follow-up model, downstream receipt and complex-account adapters are being integrated against existing contracts. The original measurements below remain pinned and are not relabelled as measurements of the follow-up implementation.

## Original installed baseline

Measured implementation: `da7ae73c75660a101a7d0af69c687744ec257bdf`, commit-pinned wheel installed into an isolated Python 3.14 research environment on Windows. Inputs are the deterministic synthetic example, 32 decision sessions (3 warmup, 29 evaluation), two trading symbols, 2 bps fees per side and 100,000 initial cash. Raw measurements are in `PERFORMANCE.json`; preparation timing and commit are in `PREPARATION.json`.

The new external package contains **47 Python source lines**, **one submission manifest** and **eight named JSON inputs**. It requires no new core strategy registration or strategy-specific research runner. Source count excludes the reusable fixture generator. Strategy configuration is the existing package configuration, not an executable workload parameter.

| Measurement | Result |
| --- | ---: |
| Two sequential complete Runner dispatches | 103.653 s |
| Two independent dispatches, two processes | 57.870 s |
| Speedup | 1.791× |
| Parallel efficiency | 89.56% |
| Sequential package cold load | 1.720–2.034 s |
| Sequential first decision | 1.399–1.409 s |
| Sequential full replay | 47.785–50.154 s |
| Host process lifetime peak | approximately 147 MiB |
| Maximum isolated worker process peak | approximately 91 MiB |

All four accounts produced the same terminal NAV, cash, available cash, 19 trades and zero rejections. NAV was `1.0465949802999999`; cash `20895.29802999999`; available cash `20735.97989999999`. Those numbers are fixture results, not investment evidence. The separate A-share path produced 11 trades, zero rejections and NAV `1.0454057639999998`, preserving different lot and settlement semantics rather than asserting cross-market result equality.

The existing worker launches isolated Python per decision. Cold/full timings therefore include process startup; there is no persistent-worker or high-frequency claim. Each Runner process loads its own immutable data; mutable account state is never shared. Memory peaks are separate process measurements, not aggregate machine memory or a 1 GiB production-host qualification. Measurements were taken on a development host alongside regression work and are not a quiet-host capacity benchmark.

A legacy specialized replay speed ratio is **not comparable**: the existing eight-symbol weekly provider and native fractional quantity-delta LIMIT packages have a different financial execution contract. The valid old-logic comparison here is the DualMA test's shared crossover calculation and independent next-open integer-share cash ledger; no fabricated performance-equivalence ratio is reported.

An earlier onboarding trial used IWM/DIA and produced universe-ineligible rejections because the reused universe accepts NYSE/Nasdaq common stock. The fixture now uses eligible IBM/ORCL identities. The measurements above include actual fills and are not the earlier no-trade trial.

Subsequent evaluation-only integration adds actual fill costs, trade counts and holdings to ResearchEvaluation and publishes scalar metrics and retention level to Tracker. The timing sample remains pinned to the measured commit above; the installed-run receipt identifies the later dispatch commit separately.
