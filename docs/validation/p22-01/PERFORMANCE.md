# Installed-environment measurement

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
