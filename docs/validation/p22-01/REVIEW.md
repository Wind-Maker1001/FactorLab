# Independent correctness review

## Third-round surface-window binding

`surface_row_from_replay` now requires original immutable inputs and derives the formal market-session calendar before assigning a P19 context. Both the retained daily dates and declared evaluation calendar must match exactly, with no missing/duplicate sessions or warmup dates. Cash-equity windows use the pinned market session closes and permit weekends/market closures; USD-M retains contiguous UTC-day valuation. Half-open civil-date bounds and exact decision-clock bounds are both bound, preventing even two different windows on the same day from sharing a surface identity.

The bounded comparability inspection also confirmed arbitrary cost labels could hide distinct actual fees. `replay_surface_binding` now provides an economic identity binding market inputs, actual fee contract, account/currency, execution schedule, exact window and risk-free rate. Gross-cap candidate sweeps remain comparable. Existing dataset, benchmark, annualization and synthetic-evidence checks remain in place; P19 surface, stability and frozen-objective implementations are unchanged.

Independent bounded re-review confirmed the exact-window identity closes the same-day pre/post-close collision and found no remaining correctness issue in this scope. Final source regression passed **8 tests** in 45.17 seconds. Fixed-commit wheel `37b6e9b28561ce622193d086b8b56d524321c145` was installed on Python 3.14; isolated installed-module acceptance passed **8 tests** in 46.07 seconds, asserting both site-packages loading and the embedded build commit. Actual replay tests cover both cash markets, USD-M, window/date rejection, fee-identity rejection and comparable P19 selection. Results are recorded in [CODEX_ROUND3_ACCEPTANCE.json](CODEX_ROUND3_ACCEPTANCE.json). Earlier six corrections and performance evidence are retained unchanged.


## Second-round bounded adapter corrections

- US equity and China A-share evaluation fill tables now declare normalized datetime dates and float64 quantities, prices and costs for empty as well as populated ledgers. Gross turnover is actual fill notional / initial cash; zero-fill studies report zero trades, costs and turnover without synthetic trades or relaxed evaluation validation.
- USD-M admits only the explicit `cash` benchmark (zero return, NAV=1). Other benchmark identities fail both direct replay and Runner admission. Discovery describes the same boundary.
- USD-M rejects any `historical=True` input before creating or restoring an account. Its per-record quote/settlement/NAV contract does not implement observation-only warmup, so accepting such records while merely suppressing orders would not preserve the financial boundary.
- The bounded horizontal inspection found cash-equity warmup silently discarded nonempty targets. Such proposals now fail before state/receipt publication, matching the formal runtime; valid observation-only warmup and committed-decision reconstruction remain supported. USD-M risk-free-rate admission now rejects infinity as cash-equity admission already does.
- Independent review identified sparse USD-M event dates being annualized as consecutive daily observations. Input admission now requires every UTC calendar day in the event span, without fabricating missing valuations; consecutive-day acceptance and sparse-day refusal are covered by regressions.
- Initial focused source regression: **77 passed** in 121.73 seconds across replay, funding, model references, downstream receipts, workload and discovery suites. The completed second-round suite additionally passed **21 tests** in 23.82 seconds (the nine installed-wheel cases are selected separately). Bounded independent re-review of the actual fixes found no remaining correctness defects after the sparse-date correction. Latest main `2ce8c9bfd35f7f514289c94e015c784b7b7daf89` merged without conflicts in `git merge-tree`. Dual-MA's example now returns empty targets for historical observations, matching the existing regime example and formal runtime. Strategy compatibility and external-example regressions passed **9 tests** in 123.59 seconds. Prior tests and performance measurements remain unchanged.


Installed commit-pinned wheel `dc9682d6` acceptance passed **37 tests** in 298.05 seconds, including nine real Runner cases (three markets × HOLD / below-unit / normal trading), CLI validation and planning, Tracker records and result unpacking. Both zero-trade cash markets reported NAV=1 and zero trades/costs/turnover. USD-M unsupported benchmarks and historical records were rejected by both CLI admission commands; funding and interrupted full-audit recovery regressions remained passing. Latest-main merged-tree regression passed **61 tests** in 143.79 seconds. Detailed financial outputs are retained in [CODEX_ROUND2_ACCEPTANCE.json](CODEX_ROUND2_ACCEPTANCE.json).

## Codex PR #387 review remediation & re-review (`46c6ff60`)

Codex reviewed `bf1dc7d4` on Draft PR `#387` and reported 1 P1 and 2 P2 defects. All three were fixed in commit `46c6ff602befb101b1db7234715776914f551f59`:

1. **(P1) Model prediction target-session binding** (`strategy_package_replay.py`, `strategy_package_models.py`, `strategies/events.py`):
   - **Root cause**: Receipt-derived prediction streams were sliced only by `observed_at` (`bisect_right`), allowing multi-target batch publications with a shared early `observed_at` to deliver a future target session's prediction to an earlier decision or silently reuse a prior session's prediction on a coverage gap.
   - **Fix**: Indexed receipt-derived prediction streams separately by target civil date (`payload.date`), strictly requiring the current target session `day_str` to be admitted with `observed_at <= decision_clock` (raising `ReferenceUnavailable` with zero fallback on missing or late targets), persisting `prediction_candidates.parquet` and `prediction_coverage.parquet` prior to `engine.run` so fail-closed gaps retain full audit tables, admitting up to `history_limit - 1` preceding calendar sessions causally for `history_limit > 1` while excluding all future targets (`date > day_str`), and keeping non-receipt reference streams untouched.
   - **Regression coverage (`test_strategy_package_models.py`)**: 6 new tests covering shared-publication multi-target exact binding, missing-target non-fallback + coverage gap persistence, late-publication rejection without fallback, pre-session causal admission, multi-receipt rolling selection parity, and `history_limit=2` bounded history excluding future targets.
2. **(P2) USD-M zero-fill evaluation failure** (`strategy_package_funding.py`):
   - **Root cause**: Empty `fills` DataFrames defaulted to `object` dtype columns, causing `ResearchEvaluation.portfolio`'s `_finite` check to reject valid zero-trade HOLD studies.
   - **Fix**: Explicitly typed `fills` columns (`execution_date: datetime64[ns]`, `symbol: object`, `executed_shares`/`execution_price`/`transaction_cost`/`trade_notional: float64`) and computed `daily['turnover'] = trade_notional / initial_cash` without inserting fake zero-amount trades or relaxing `ResearchEvaluation`.
   - **Regression coverage (`test_strategy_package_funding.py`)**: parameterized HOLD and below-step zero-fill tests asserting `orders == 0`, `fills.json == []`, `number_of_trades == 0.0`, `total_transaction_cost == 0.0`, `portfolio_turnover == 0.0`, `final_nav == 1.0`, while preserving exact filled-run fees/orders/NAV.
3. **(P2) USD-M `full` event audit recovery** (`strategy_package_funding.py`):
   - **Root cause**: `full_events` reinitialized empty on restart, omitting committed prefix events and pending-receipt events on recovery.
   - **Fix**: Persisted the original strategy decision `event` into `pending.json` and `decision_receipts.jsonl` only when `output_level == 'full'` (zero extra overhead for `summary`/`standard`), restored the complete event prefix up to `committed_count` while truncating torn/uncommitted tails, preserved pending events across restarts without re-invoking `strategy.decide` or fabricating historical events, and always wrote `events.json` in `full` mode even when all decisions committed prior to interruption.
   - **Regression coverage (`test_strategy_package_funding.py`)**: 5-scenario fault-injection suite (post-multi-commit crash, post-pending-receipt crash before execution, post-all-committed crash before `events.json`, torn uncommitted journal tail, and repeated multi-stage crashes), verifying byte-for-byte equality across all 8 artifacts (`events.json`, `decisions.json`, `accounts.json`, `orders.json`, `fills.json`, `funding.json`, `study.json`, `evaluation.json`) against an uninterrupted cold run.

### Verification & bounded independent re-review (`46c6ff60`)

- Targeted source-tree regression (`test_strategy_package_models.py`, `test_strategy_package_funding.py`, `test_strategy_package_replay.py`, `test_strategy_package_receipts.py`, `test_strategy_package_workloads.py`, `test_research_discovery.py`): **62 passed**.
- Installed-wheel P22-06 CLI & discovery regression (`test_research_query_cli.py`, `test_research_discovery.py` on `46c6ff60` wheel): **25 passed**.
- Commit-pinned wheel (`46c6ff60`, Python 3.14) installed acceptance ([CODEX_FIXES_ACCEPTANCE.json](CODEX_FIXES_ACCEPTANCE.json)):
  - Multi-target `PredictionReceipt` via installed Runner (32 sessions sharing `2024-01-05T22:00:00Z`): every session received exact target date and unique score (`19` trades, `final_nav=1.0465949802999999`, `unpack=SUCCEEDED`), and gap day refused fallback with `status=MISSING` retained in `prediction_coverage.parquet`.
  - USD-M zero-fill HOLD via installed Runner: `orders=0`, `final_nav=1.0`, `number_of_trades=0.0`, `total_transaction_cost=0.0`, `portfolio_turnover=0.0`, `tracker_records=2`, `events_count=3`, `unpack=SUCCEEDED`.
  - USD-M `full` multi-interruption recovery vs continuous cold run in installed wheel: exact equality across all 8 audit artifacts (`events_count=3`, `orders=4`, `funding=-0.153540`, `final_cash=1052.001640`, `final_nav=1.05200164`).
- Bounded independent re-review of `46c6ff60`: **Approved (0 CRITICAL, 0 MODERATE)**. One non-blocking minor note recorded: if a single strategy declares distinct `history_limit` values across multiple prediction symbols and a pre-window date has a gap on the shorter-limit symbol, `eligible_history[-k:]` may reach one earlier admitted session while remaining strictly causal and recording the gap in `prediction_coverage.parquet`.

## Follow-up validation, independent review and installed-wheel acceptance (`61672a47`)

### Bounded independent review and fixes

An independent read-only code and scientific-method review audited `strategy_package_models.py`, `strategy_package_receipts.py`, `strategy_package_funding.py`, `strategy_package_replay.py`, `strategy_package_workloads.py`, `worker.py` (`--persistent`), `loader.py` (`persistent=False` default + `_PersistentWorkerSession`), and the merged P22-06/P22-03 interfaces (`research_contracts.py`, `research_discovery.py`, `research_tasks.py`, `research_records.py`, `research_batch.py`).

One **CRITICAL** and six **MODERATE** findings (plus two **MINOR** items) were identified and fixed at commit `61672a47`:

1. **(CRITICAL) USD-M `book_funding` reverted in-memory quotes before `strategy.decide()`**: `broker.set_quote(quote)` previously updated only memory, so `execution.book_funding()` -> `controller._atomic()` reloaded the prior bar's `mark_price` from SQLite before constructing the decision event. Fixed by persisting quotes atomically via `controller._atomic(_apply_quotes)` prior to `book_funding`; verified with an explicit regression assertion (`events[1]['account']['positions']['NEWUSDT']['mark_price'] == '110'`).
2. **(MODERATE) Persistent research worker timeout shutdown ordering**: `_PersistentWorkerSession.close()` previously closed `stdin` before terminating a hung child process and closed streams prior to joining IO threads. Fixed via `close(force=True, join_thread=...)` strictly executing `_terminate_and_reap(proc, close_streams=False)` -> join IO & stderr threads -> `_close_proc_streams(proc)`.
3. **(MODERATE) Persistent worker cleanup & framing safety**: moved `read_spec(instance._call('describe'))` inside the `try/except: instance.close()` guard, registered active persistent sessions in `_PERSISTENT_SESSIONS` with `atexit` cleanup, and exited `_run_persistent` immediately on framing or initialization errors. Production `LoadedStrategy.from_strategy_package(...)` remains `persistent=False` one-shot by default.
4. **(MODERATE) P19 `surface_row_from_replay` context validation**: enforced exact `dataset_id`, `benchmark_id`, `periods_per_year` match and rejected relabelling `SYNTHETIC` replays as non-synthetic qualifications.
5. **(MODERATE) `analyze_replays` incomparable panel & annualization**: blocked `evaluate_overfitting` when `panel.status == 'UNAVAILABLE'` and propagated actual replay `periods_per_year` / `risk_free_rate` instead of hardcoding `252` / `0.0`.
6. **(MODERATE) USD-M definition & evaluation validation**: validated `data` provenance, `evaluation` contract, positive settlement `mark_price`, defaulted 24/7 USD-M annualization to `periods_per_year=365`, fixed mid-run crash recovery (`controller.reconcile()` on restored SQLite stores at `committed_count >= 1`), and enforced `output_level` retention (`summary` / `standard` / `full`, writing `events.json` on `full`).
7. **(MODERATE) Manifest vs workload input consistency**: enforced market-specific input requirements and nonempty `events` inside `strategy_package_workloads.validate_inputs` so `validate --json` catches mismatches before `start_task`.
8. **(MINOR) Discovery summary & prospective observation binding**: added `strategy_package_replay` fields to `research_discovery._study_summary` whitelist and rejected empty `maintenance_configuration['observation']` in `freeze_and_register`.

A second independent re-review of commit `61672a47` confirmed **Approved — zero CRITICAL or MODERATE defects remaining**. Three non-blocking minor notes remain documented for future polish (`math.isfinite` pre-check on USD-M `risk_free_rate`, `WeakSet` for `_PERSISTENT_SESSIONS`, and full-event backfill on resumed USD-M `full` runs).

### Targeted regressions and installed-wheel acceptance (`61672a47`, Python 3.14)

- Targeted source-tree regression after review fixes (`test_strategy_package_funding.py`, `test_strategy_package_receipts.py`, `test_strategy_package_models.py`, `test_strategy_package_replay.py`, `test_strategy_package_workloads.py`, `test_research_discovery.py`, `test_worker_resource_receipts.py`): **69 passed, 1 skipped** (Linux `/proc` accounting).
- Earlier full strategy-package suite including DualMA / V179 / Funding Carry / Grid compatibility & external example: **41 passed**.
- Installed-wheel P22-06 CLI, discovery and P22-03 econometrics runner regression (`test_research_query_cli.py`, `test_research_discovery.py`, `test_financial_econometrics_runner.py`): **27 passed** (plus **56 passed** across all four P22-06 discovery/tracker CLI suites).
- Commit-pinned wheel (`61672a47`) installed into `D:\Environments\factorlab-py314` completed end-to-end acceptance (`INSTALLED_ACCEPTANCE.json`, `DOWNSTREAM_INTEGRATION.json`, `PERFORMANCE_FOLLOWUP.json`):
  - P22-06 `capabilities` (24 entries, both `strategy_package_replay` and `financial_econometrics` present) and `describe strategy_package_replay` (`DECLARED`, 2 conditional input contracts).
  - US cash equity (`validate --json`, `plan --json`, 2-copy sequential/parallel `measure_strategy_package.py`, `unpack`, Tracker `results`): 19 trades, 0 rejections, `final_nav=1.0465949802999999`, exact 4-way parity (`default`/`lightweight` × `one_shot`/`persistent`, up to **12.45×** speedup).
  - China A-share (`validate --json`, `plan --json`, `local`, `unpack`): 11 trades, 0 rejections, `final_nav=1.0454057639999998`, `4.897 s`.
  - Model-receipt-fed replay via Runner (`prediction_definition` + `prediction_receipt_ridge`): 19 trades, `final_nav=1.0465949802999999`, 32 candidate & 32 coverage audit rows, `independent_prospective_evidence=false`.
  - Bounded native USD-M replay via Runner (`validate --json`, `plan --json`, `local`, `unpack`): 4 orders (long/close/short/close), `funding=-0.153540`, `final_cash=1052.001640`, `final_nav=1.05200164`, `1.090 s`.
  - Downstream integration (B1 cross-strategy risk on two real strategies `lookback=3` vs `lookback=5`, B2 TCA with zero fee residual and explicit `arrival_price=None`/`impact='UNKNOWN'`, B3 P21-05 `freeze_and_register` producing `WAITING` nodes only with `historical_replay_independent=false`, B4 P19 `bootstrap_uncertainty`, `diagnose_stability`, `FrozenObjective`, and `evaluate_overfitting`).

## Original delivery

Independent review covered the replay controller, existing-engine callback, operator trust resolution, Runner registration and Tracker integration.

Three concrete findings were corrected:

1. Recovery parsed an unpublished torn JSONL append and could fail despite a valid committed checkpoint. Recovery now reads exactly the checkpoint-published receipt count and truncates the unpublished suffix before appending. A torn committed record remains an error. Tests append a partial record and require all committed decisions to remain unrepeated.
2. Initial checkpoint publication preceded journal creation. The journal is now created and flushed before the first checkpoint is published. A test interrupts initial checkpoint publication and resumes from the resulting orphan empty journal.
3. Callback-created targets omitted the existing precomputed-target causality check. The callback now rejects a close timestamp at or after the next opening timestamp. A supplied overlapping-session counterexample exercises the rejection.

A second independent inspection of the corrected sections found no remaining defect in these three fixes. The integrated package/workload/example/compatibility/registration and existing cross-market regression run passed 341 tests in 199.59 seconds on Python 3.14. The subsequent focused example/recovery run also passed after switching the external fixture to eligible IBM/ORCL common-stock identities. A separate legacy-entry, Custom Strategy and replay regression passed 39 tests in 25.81 seconds. Later fill-metric integration passed the focused replay suite, including checks that evaluation trade counts and transaction costs equal the actual ledger.

Checkpoint publication defines the durable decision boundary. A decision whose receipt has not reached the atomic checkpoint may be recomputed after interruption; already published decisions are reconstructed without calling `decide` again. Package code remains decision-only trusted local code, so replay does not authorize external trading side effects.
