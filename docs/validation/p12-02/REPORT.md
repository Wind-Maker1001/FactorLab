# P12-02 research consolidation

Baseline: `89f2f67756cf02f0f5ed36242ced820d4ff9eac3`.

## Mechanism and dependency decisions

| Series | Financial mechanism / dependency | Treatment |
| --- | --- | --- |
| R09 / `grid_f11_f08_offline` | F11 exit and F08 rotation through the authoritative Paper lifecycle | Preserve execution and historical workers; share stochastic input preparation |
| R10 / `grid_funding_adaptive` | Funding-sensitive B and volatility-adaptive C policies on the existing grid execution | Share execution-artifact acquisition between single/multiple overlays; B still cannot share a ledger across funding regimes |
| R11 / `p8_r11_unified_lifecycle` | R09 lifecycle with R10 policies, funding-before-fill ordering and generation reconciliation | Preserve adapter and state machine; share only scenario preparation |
| `grid_parameter_study` / validation | Frozen shared paths, trace reductions, passive controls, chronological validation and Paper audits | Share candidate evaluation and summaries between legacy cells and registered frozen-path scans; remove unused validation `_metrics` |
| F03 | Economic tail diagnostics and complete checkpoint-prefix audit | Preserve protocol and report |
| F04a | Same frozen F03 paths under different order lifetimes | Preserve paired completeness and baseline verification |
| F04c | Minute OHLC/close/quote-clock reachability evidence | Preserve independently; a touch is not a confirmed fill |
| F06 | Frozen path-slot allocation, all-path statistics, unsupported-path Paper resolution | Preserve seed allocation, denominator and statistics |
| Funding families | Retrospective overlay, in-ledger settlements and funding-sensitive decisions differ | Do not substitute an overlay for account cash or reuse B's execution across regimes |
| Forward families | Protocol → evidence admission → shadow observation | Preserve layers and inactive financial contract; shadow observation does not authorize fills |

No historical entry was deleted or moved solely to reduce a directory count. Existing CLI paths, study functions, original configurations and issued historical evidence remain available at their original locations. The removed `_metrics` helper had no source/test/tool consumer; validation already uses `reduce_paths`.

## Actual consolidation

- R09/R10/R11's six-scenario generation: three implementations → one existing `grid_synthetic` implementation plus small protocol adapters. R10 regime/jump batch32, R09/R11 batch64, seed offsets, jump volatility metadata, labels, receipt and skip semantics remain distinct.
- Paired Paper execution: duplicated in-memory/persisted artifact acquisition and FIFO setup → one helper in `grid_funding_adaptive`. Single/multi-overlay metrics remain separate where their report responsibilities differ.
- Parameter cells and registered scans use the same `run_scan` / `evaluate_prices`, matched controls and exact summary definitions. Existing `run_cell` output fields and failure status remain compatible.
- Registered defaults now have one source for both admission and execution, removing separately maintained path/step/batch/seed defaults.
- MC-01/03/R14 baseline input setup: three implementations → one in the existing `run_grid_monte_carlo` tool. MC05 grid/rules setup: four → one, frozen receipt verification: two → one in the existing convergence tool. The seven affected CLI files remain executable; the three input-setup families shrink from nine independent implementations to three.
- `grid_scan` joins the existing manifest whitelist, workload admission and isolated worker. It does not add a scheduler or an alternate execution engine. Configuration/API usage: [frozen-path parameter scans](../../research/frozen-path-parameter-scans.md).

Production Python change: `src/` **+325 / -562 = -237 lines**; `tools/` **+78 / -62 = +16 lines**; combined **221 lines removed net**. Tests, synthetic golden data, example configurations and this evidence are separate additions, not counted as production-code reduction.

Physical Python files remain **61 experiments / 132 tools/research**. The reference file-count goals (<30 experiments, half as many tool scripts) are not reached. Preserving effective old paths and distinct financial protocols takes precedence over renaming/moving files or hiding thin wrappers from the count. The 9→3 figure describes only the three consolidated input-setup families, not the entire tools directory.

## Numerical evidence

[Numerical comparison](numerical-comparison.json) records:

- R09/R10/R11: seed 912, 67 paths per scenario, baseline/new elementwise equality. Frozen regression fixtures retain full arrays for indices 0, 1, 31, 32, 33, 63, 64, 65 and 66, spanning both batch boundaries. Calibration failure and zero/omitted R11 scenario counts are included. Golden generation used Python 3.12.7; regressions also pass on Python 3.13.9.
- Legacy parameter cell: seed 1729, five paths, two candidates, batch two (partial final batch). All seven persisted candidate/control arrays and every summary/paired field are exact after excluding elapsed time.
- Funding historical paired replay: baseline/new single and multi-overlay results are exact in both persisted and in-memory modes, including zero and positive funding overlays (six result reports).
- Registered replay/scan tests compare full candidate/control arrays and summaries against direct existing execution for both explicit historical paths and seeded MC paths. Maximum absolute numerical difference is **0**.

The small historical test paths are execution examples, not new empirical financial evidence. Existing historical receipts and admission claims are not replaced by these checks.

## Validation

Python 3.13.9, NumPy 2.3.4, single-threaded BLAS/OMP:

- Scenario golden, registered scan, batch/workload/dispatch, input CLI and MC protocol regressions: **146 passed** (timezone representation warnings from the existing MC datetime conversion).
- Funding adaptive, R10 review regressions, R09 lifecycle, R11 lifecycle/remediation and parameter-study regressions: **66 passed**.
- Final CPU-placement/registered-batch regressions: **62 passed**.
- Installed wheel at commit `65ba0ecbf8d098938c99380e053ab180032fa14b`: all three tasks succeeded through the isolated local batch runner. The environment includes the existing `research`, `monte-carlo-benchmark` and `monte-carlo-native` extras.
- Certified historical replay: two 24-step windows from 2026-07-15 through 2026-07-17; source bars receipt `16aa66258880efdace966880f59691a29cb74f4f87428240a5ef247ad044a2ab`. Both candidates match existing chronological replay with maximum absolute difference **0**.
- Installed GBM: seed 1729, five paths, 12 steps, batch two; terminal values, drawdowns and statistics match direct execution exactly. Installed frozen-path scan: two candidates over five paths; candidate/passive-control arrays and summaries match direct execution exactly.
