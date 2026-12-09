# P19-07 — Full-account Grid replay performance

## Baseline and diagnosis

Implementation baseline: `20472893ad236c88bce02388889b0f9f94c73cf6` (latest origin/main at task checkout).

The P19-06 A schedule was replayed against immutable Binance hourly version `8c8f6eff169ae73b1779c9cc6b6508e2b93e1ceb102275ff617d0820590be5c3`, from 2024-03-01 for 5,880 hours, using the unchanged P19-06 specification. The full account reproduced zero fills, terminal equity 10,000 USDT, and the March 13 08:00 BREAKOUT pause.

On Python 3.14.0, NumPy 2.3.4 and pandas 2.3.3, cProfile measured 1,054.70 seconds wall and 1,006.06 seconds CPU, with peak working set 241,557,504 bytes. This is instrumented timing, not directly comparable to P19-06's uninstrumented 524–584 seconds. Instrumented cost was 179.37 seconds per thousand bars.

| Baseline cumulative cost | Calls | Seconds |
|---|---:|---:|
| BudgetGrid staging | 5,890 | 239.53 |
| Checkpoint and other fingerprints | 29,450 | 381.46 |
| PaperStore save | 5,891 | 297.93 |
| PaperState cloning | 11,782 | 206.48 |
| BudgetGrid observation | 5,880 | 14.55 |

Times overlap through nested calls and must not be added. Accumulated budget events are copied, encoded and fingerprinted on every account command. History length therefore introduces quadratic aggregate work even after orders expire and the account pauses. Observation DataFrame construction is not the primary historical bottleneck.

A separate 720-hour oscillating account uses the existing integration fixture's price geometry, historical-style eight-hour funding, restricted participation and a mid-account risk-budget reduction. Its baseline cProfile run took 47.61 seconds; staging cost 7.77 seconds, fingerprints 13.82 seconds, and PaperStore save 11.07 seconds. This is a synthetic diagnostic, not traded historical effectiveness evidence. The baseline replay/budget regression suite passed 30 tests in 12.24 seconds under cProfile.

## Implementation under validation

The offline RegimeReplay path selects an append-only budget-event table in the existing transactional PaperStore database. Audit rows and the account checkpoint commit or roll back in the same transaction. The separate table does not consume the existing 10,000-event financial journal allowance or alter its event cursor. The recovery checkpoint holds the event count, hash-chain tip and current budget state rather than the cumulative audit payload. Restoration reads all budget events in sequence, verifies their count and hash chain, and publishes the restored state only after validation. Production BudgetGrid keeps its existing default history representation. Research staging copies the event list but shares existing event dictionaries, which the execution machinery only appends to, never edits.

Validation candidates and held-out study accounts can use an explicitly bounded two-process spawn pool (`--workers 2`); default execution remains serial. Validation submits at most two missing mappings per batch; completed/reused mapping identities retain all declared candidate records, and worker exceptions become failed trials through the existing selector. The selection lock still precedes all held-out execution, and parent-side result publication follows declared arm order. `--output-level audit` retains hourly account state, the complete ordered order-event journal, funding ledger, final order snapshots and lifecycle evidence. Summary mode executes the identical account transactions and only omits these extra returned/persisted payloads.

The final 5,880-hour single-account uninstrumented replay took 11.971 seconds wall and 11.531 seconds CPU, versus 577.039 wall and 547.438 CPU for legacy history: 48.20× wall-clock speedup. Peak working set fell from 231.91 to 215.10 MiB. The final replay retained all 5,880 budget observations and the same no-entry/expiry/pause lifecycle.

Exact differential comparisons cover daily receipts, every hourly cash/inventory/NAV/fee/funding/risk row, fills, budget observations, final order snapshots, cancellation lifecycle and ordered order confirmations. The 720-hour partial-fill historical case uses the existing May 2024 validation account with participation reduced to 0.00000002, identically in both implementations; this is an execution-economics sensitivity case, not a claim about actual venue fills. It contains 9 submissions, 3 PARTIALLY_FILLED reports, 1 FILLED report and 8 cancellations. All audit receipts match exactly. The ordinary 61-day historical validation account retains 2 fills and 8 nonzero inventory funding postings; its complete settlement ledger also retains zero-quantity settlement instants.

The complete research study was executed with two workers and reused identical-protocol validation receipts. All ten held-out Grid/signal accounts and the selection lock match P19-06 exactly, excluding elapsed-time fields. Separate spawned validation tests execute actual accounts, retain deliberately invalid candidates as FAILED, and compare selected policies, full candidate ledgers and return panels with serial execution. Summary/audit financial equality, checkpoint continuation, checkpoint-failure rollback and altered-journal rejection are tested.

Existing mapping-identity deduplication is retained; no broader payoff-based equivalence or candidate removal is introduced. Default execution remains one worker for the 2-vCPU/1-GiB production envelope; two workers are opt-in for offline research. No production resident process, dependency, CI workflow or public task registration is added.

## Final uninstrumented matrix

Each comparison uses identical data, account configuration and execution economics. Times are single-run end-to-end account wall/CPU measurements after market input preparation; file export occurs afterward. Independent-account timing includes process startup and transfer. Peak RSS includes imported research libraries.

| Account / bars | Wall before → after (s) | CPU before → after (s) | Peak RSS before → after (MiB) | Fills | Wall speedup |
|---|---:|---:|---:|---:|---:|
| Original no-entry / 72 | 0.256 → 0.226 | 0.250 → 0.203 | 210.14 → 209.40 | 0 | 1.13× |
| Original no-entry / 720 | 8.702 → 1.507 | 8.172 → 1.453 | 209.87 → 208.38 | 0 | 5.78× |
| Original no-entry / 5,880 | 577.039 → 11.971 | 547.438 → 11.531 | 231.91 → 215.10 | 0 | 48.20× |
| Oscillating funded / 72 | 0.414 → 0.300 | 0.391 → 0.297 | 153.07 → 152.16 | 20 | 1.38× |
| Oscillating funded / 720 | 21.490 → 6.245 | 20.500 → 6.062 | 165.32 → 163.23 | 361 | 3.44× |
| Existing May–June historical / 1,464 | 33.779 → 3.010 | 32.641 → 2.891 | 208.87 → 207.86 | 2 | 11.22× |

For the original no-entry path, wall seconds per thousand bars are 3.55 → 3.14 (72), 12.09 → 2.09 (720), and 98.14 → 2.04 (5,880). The legacy per-bar cost increases with accumulated history; the journal implementation's medium/long cost is approximately constant. A shallow copy of the append-only audit reference list remains in staging, so the implementation does not claim strict asymptotic linearity for unlimited histories.

Five independent 5,880-hour optimized accounts took 59.922 seconds with one worker and 38.481 seconds with two: 1.56× parallel speedup. Replay-region CPU was 57.266 seconds serial. The two-worker process-tree CPU measurement was 61.641 seconds, using parent replay-region CPU plus the maximum observed lifetime CPU for each unique worker PID, including worker imports/startup. The sum of unique process peak RSS was 629.62 MiB, a conservative bound rather than a synchronously sampled peak; serial peak RSS was 225.92 MiB. Each result retained the same daily account, fills, budget events and financial metrics. `measurements.json` retains per-process PID, CPU and memory receipts.

## Final bottlenecks and regression evidence

The final 5,880-hour cProfile run took 21.782 seconds, versus 1,054.700 seconds before (48.42× instrumented speedup). Budget staging fell from 239.534 to 0.243 seconds across 5,890 calls; fingerprinting from 381.462 to 2.314 seconds (35,330 final calls, including one small hash-chain update per budget event); PaperStore save from 297.927 to 1.814 seconds across 5,891 calls; PaperState cloning from 206.484 to 0.638 seconds across 11,782 calls. Budget observation now dominates at 11.212 seconds across 5,880 calls, including schedule lookup and Pandas construction. The short traded diagnostic additionally identifies authoritative turnover reconstruction/order-event decoding as a remaining fill-heavy cost. These are documented rather than bypassing account authority or adding a second execution engine.

The final targeted regression set passed **91 tests in 29.18 seconds**, covering Grid execution, regime budgets, replay adapters, scheduling and study orchestration. Tests include summary/audit equivalence, actual spawned account equivalence, failed candidate ledger preservation, checkpoint continuation, transactional append rollback, and payload/missing-row/sequence corruption rejection. Corrupt restore leaves the instance unpublished and fresh.

The complete two-worker historical study finished in 66.05 seconds with identical-protocol validation reuse. This is not a from-scratch validation-campaign timing. Its ten held-out financial accounts and selection lock match P19-06 exactly. Compact receipts are `financial-differential.json`, `long-account-differential.json`, `partial-final-differential.json`, `study-differential.json`, `profile-summary.json` and `measurements.json`. Superseded implementation/export failures are retained in `failed-attempts.json`.

## Reproduction

These are historical reproduction commands. Run from the original FactorLab checkout `3e5f93c06aa9b2eb881ebd79c3881194ccbb3b82` with its research environment and authorized inputs, not the current public checkout. Controller sources are preserved in FactorLab-Research under `archives/engineering/grid/`; the original schedule is preserved under `projects/regime_optimization/`. Original receipt and performance identities remain unchanged.

```bash
python tools/research/benchmark_grid_replay.py --hours 5880 --profile \
  --data <versioned-binance-hourly-root> \
  --schedule docs/validation/p19-06/historical/grid/A-schedule.csv \
  --output <new-output-directory>
python tools/research/benchmark_grid_replay.py --hours 720 --profile \
  --output <new-synthetic-output-directory>
python tools/research/benchmark_grid_replay_suite.py \
  --data <versioned-binance-hourly-root> --output <new-matrix-directory>
python tools/research/compare_grid_replays.py <legacy-account> <journal-account> \
  --audit --order-events --output <new-differential-json>
python tools/research/run_regime_optimization.py \
  --data <versioned-binance-hourly-root> \
  --specification configs/research/p19_06_regime_optimization.json \
  --validation-source docs/validation/p19-06/historical \
  --workers 2 --output <new-study-directory>
python -m pytest tests/research/test_regime_optimization_replay.py \
  tests/research/test_grid_regime_budget.py \
  tests/research/test_regime_optimization_study.py \
  tests/research/test_regime_optimization_grid.py \
  tests/research/test_grid_execution.py -q
```

Outputs contain profiler statistics, wall/CPU and process memory measurements, full daily account results, fills and budget events. Large local replay outputs are not duplicated in this repository.
