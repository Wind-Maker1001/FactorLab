# Installed-environment measurement

## Installed-wheel 4-way worker & runtime-profile matrix (commit `61672a47`)

Replay separates package verification, input preparation, loader, worker spawn, child-reported stages, decision roundtrips, causal event preparation, checkpoint publication, account execution and evaluation. Worker stage timings reuse the existing P18 resource receipts; they are nested measurements, not additive wall-time categories.

To eliminate per-decision Python process startup and repeated dependency preloading during historical research without altering production one-shot isolation, `LoadedStrategy.from_strategy_package(..., persistent=False)` retains `persistent=False` as the unchanged production default, while research replay (`run_replay` / `run_funding_replay`) defaults to `persistent_worker=True`: one isolated, clean-environment, audit-hook-guarded child subprocess per pinned replay run, with fresh strategy instantiation per decision and `atexit`/timeout reaping.

Measured on the commit-pinned wheel (`61672a4719bfbb548603292ac106e67df96ad333`) installed into Python 3.14 (`D:\Environments\factorlab-py314`), over the identical 32-decision (3 warmup, 29 evaluation) external US equity strategy, inputs, fees and `standard` output level (raw JSON in `PERFORMANCE_FOLLOWUP.json`):

| Mode | Runtime profile | Worker mode | Elapsed (s) | Speedup vs default one-shot | `prepare_runtime_dependencies` (s) | `worker_process_spawn` (s) | `execute_decision` (s) | Worker max peak (MiB) |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseline one-shot | `default` | `one_shot_worker` | 56.432 | 1.00× | 39.718 | 0.242 | 0.0088 | 90.81 |
| Lightweight one-shot | `lightweight` | `one_shot_worker` | 15.850 | 3.56× | 1.339 | 0.251 | 0.0096 | 31.99 |
| Default persistent | `default` | `persistent_research_worker` | 5.563 | **10.14×** | 1.077 | 0.0070 | 0.0078 | 90.27 |
| Lightweight persistent | `lightweight` | `persistent_research_worker` | 4.534 | **12.45×** | 0.056 | 0.0077 | 0.0064 | 24.46 |

Exact DataFrame and payload parity passed across all four configurations for `nav`, `trades`, `positions`, `rejections`, `decision_payloads` and `state` (`final_nav=1.0465949802999999`, `final_cash=20895.29802999999`, `trades=19`, `rejections=0`).

### Installed Runner dispatch with persistent research worker (commit `61672a47`)

Running `measure_strategy_package.py` (`--copies 2 --workers 2`, `default` profile) on the installed wheel with `persistent_research_worker`:

| Measurement | Original one-shot baseline (`da7ae73c`) | Persistent research worker (`61672a47`) | Improvement |
| --- | ---: | ---: | ---: |
| Two sequential complete Runner dispatches | 103.653 s | **18.759 s** | **5.53×** |
| Two independent dispatches, two processes | 57.870 s | **12.432 s** | **4.65×** |
| Parallel speedup / efficiency | 1.791× / 89.56% | 1.509× / 75.44% | — |
| Single replay elapsed (inside Runner) | 47.785–50.154 s | **5.687–6.299 s** | **~8.0×** |
| China A-share Runner dispatch (`lightweight`) | 17.004 s | **4.897 s** | **3.47×** |
| Bounded USD-M Runner dispatch (`lightweight`) | — | **1.090 s** | — |

The lower parallel efficiency (75.44% vs 89.56%) reflects that per-replay compute shrank ~8× so fixed Runner staging, subprocess launch, Tracker and bundle I/O now form a larger fraction of total dispatch wall time. All sequential and parallel accounts remained strictly isolated and produced identical terminal financials.

### Large immutable panel loading measurement

To evaluate whether shared-memory panel loading is justified inside P22-01, we generated a 500-symbol × 252-session (126,000 rows, 5.70 MiB) immutable Parquet bar panel and measured full read + per-session `groupby` construction:

- Single process: **0.101 s** (host lifetime peak 252.2 MiB)
- Two independent worker processes (parallel via `ProcessPoolExecutor`): **0.183–0.189 s** per worker (137.1–137.3 MiB peak each; **1.426 s** wall time including Windows process spawn)

Data loading accounts for ~0.1–0.2 s even at 126,000 rows, confirming that per-decision worker startup (previously 40–56 s) was the real bottleneck. Shared-memory panel loading across large parameter sweeps is intentionally deferred to P22-02 rather than introducing premature cross-process memory machinery in P22-01.

## Prior source-tree follow-up comparison (commit `ccbd334c`, preserved)

A prior source-tree comparison of the same Decimal-only external strategy measured **47.797 s** (`default` one-shot) vs **15.321 s** (`lightweight` one-shot, **3.120×**), confirming `prepare_runtime_dependencies` (32.168 s vs 1.345 s) as the dominant one-shot cost (raw fields preserved in `PERFORMANCE.json`).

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
