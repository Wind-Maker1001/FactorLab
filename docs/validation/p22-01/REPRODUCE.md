# Reproduce the installed research path

Use Python 3.14 and the repository's pinned research dependencies in an isolated research environment. Run the following from a checkout of the implementation commit, substituting fresh absolute directories. Do not use an editable install for Runner qualification: the Runner requires wheel-embedded `research-build.json`.

```sh
COMMIT=$(git rev-parse HEAD)
python tools/research/build_research_wheel.py --commit "$COMMIT" --output /absolute/wheel
python -m pip install --no-deps --force-reinstall /absolute/wheel/*.whl
python -m examples.strategy_package_research.prepare prepare /absolute/us-input \
  --commit "$COMMIT" --market us_equity --output-level standard
export FACTORLAB_RESEARCH_STRATEGY_ROOT=/absolute/us-input/releases
python -I -m factorlab.experiments.research_batch validate --manifest /absolute/us-input/manifest.json
python -I -m factorlab.experiments.research_batch plan --manifest /absolute/us-input/manifest.json
python tools/research/measure_strategy_package.py \
  --manifest /absolute/us-input/manifest.json --output /absolute/us-measure \
  --copies 2 --workers 2
python -I -m factorlab.experiments.research_batch unpack \
  --source /absolute/us-measure/sequential-0/local --output /absolute/us-unpacked
python -m examples.strategy_package_research.prepare prepare /absolute/cn-input \
  --commit "$COMMIT" --market china_ashare --output-level standard
export FACTORLAB_RESEARCH_STRATEGY_ROOT=/absolute/cn-input/releases
python -I -m factorlab.experiments.research_batch dispatch \
  --manifest /absolute/cn-input/manifest.json --output /absolute/cn-dispatch
```

The measurement runs independent sequential and parallel accounts through actual dispatch, including staging, isolated execution, Tracker records and result bundling. Each account has a separate output directory and mutable state. Financial terminal values must agree. Timing includes controller and bundle overhead; replay timings are separately reported. Host and isolated-worker memory peaks are distinct process measurements, not aggregate fleet RSS.

The trusted release root is host authorization, not part of the staged data submission. A local worker inherits it. No cloud deployment or remote package upload is involved.

## Local regressions

```sh
python -m pytest tests/research/test_strategy_package_replay.py \
  tests/research/test_strategy_package_workloads.py \
  tests/research/test_strategy_package_example.py \
  tests/research/test_strategy_package_compatibility.py \
  tests/research/test_registered_research.py tests/cross_market -q
python -m pytest tests/research/test_strategy_workloads.py \
  tests/research/test_custom_strategy.py \
  tests/research/test_custom_strategy_rejections.py -q
```

## Third-round surface-window acceptance

`surface_row_from_replay` requires `inputs=original_inputs`. Derive the required half-open bounds and `cost_definition` with `replay_surface_binding(output_dir, original_inputs)` before creating the P19 `SurfaceContext`; the converter independently checks that binding rather than trusting the supplied context.

```sh
python -m pytest tests/research/test_strategy_package_surface_window.py \
  tests/research/test_strategy_package_receipts.py -q
```

For fixed-commit installed-wheel acceptance, build/install that commit with the commands above, set `FACTORLAB_SURFACE_WHEEL_COMMIT` to its full hash and use `python -I -m pytest -o pythonpath=` with the same test paths. The tests assert the installed module and embedded build commit before binding market calendars. They exercise actual replays, both cash-market closure/weekend gaps, USD-M missing dates, duplicate and inconsistent evaluation calendars, warmup exclusion, different costs, same-day pre/post-close windows, and existing P19 stability/frozen-objective selection of genuinely comparable candidates.

## Second-round adapter acceptance

Run `tests/research/test_strategy_package_round2.py` alongside the existing replay, funding, model-reference, receipt, workload and discovery suites. It covers both cash markets with HOLD and below-lot targets, observation-only warmup versus forbidden warmup targets, USD-M cash-only benchmark binding, pre-execution historical-event refusal on fresh and interrupted accounts, finite risk-free rates, and consecutive UTC-day valuation coverage.

For installed-wheel Runner acceptance, first build and install the implementation commit using the wheel commands above. Unset `PYTHONPATH`, set `FACTORLAB_ROUND2_WHEEL_COMMIT` to that full commit, and run:

```sh
python -I -m pytest -o pythonpath= tests/research/test_strategy_package_round2.py \
  tests/research/test_strategy_package_funding.py -q
```

The nine installed Runner cases cover HOLD, below-unit and normal trading for US equity, China A-share and USD-M through `validate --json`, `plan --json`, `local`, `unpack` and Tracker `results`. They also require unsupported USD-M stock/index/crypto benchmarks and historical records to fail both CLI admission commands. Set `FACTORLAB_ROUND2_EVIDENCE_DIR` to an existing empty directory to retain per-case machine-readable financial results. The installed test asserts that `factorlab` is loaded from `site-packages`, not the checkout.

## Evaluation interpretation

The replay uses existing portfolio ResearchEvaluation with benchmark returns aligned to the evaluation window. Standard output retains net NAV, trades, positions, rejections, action and execution evidence for subsequent research. Tracker binds costs, package identity, source qualification and input receipts.

The short synthetic fixture supports financial-contract and onboarding evidence only. P19 statistical-significance or prospective qualification cannot be inferred from it. Cross-strategy risk requires separately aligned net-return histories; TCA requires its execution benchmark inputs; cross-market economics requires its own scenario/cost definitions. None of those conclusions is manufactured automatically from this fixture's NAV.

## Follow-up contracts & P22-06 formal discovery

After merging P22-06 (`#388`) and P22-03 (`#389`), `strategy_package_replay` is discoverable and validated through the formal machine-readable Runner CLI:

```sh
python -I -m factorlab.experiments.research_batch capabilities
python -I -m factorlab.experiments.research_batch describe strategy_package_replay
python -I -m factorlab.experiments.research_batch validate --json --manifest /absolute/us-input/manifest.json
python -I -m factorlab.experiments.research_batch plan --json --manifest /absolute/us-input/manifest.json
```

For a Decimal-only strategy, pass `--runtime-profile lightweight` to the existing fixture preparation command and retain its new package identity. Research replay defaults to the isolated persistent research worker (`persistent_worker=True`); pass `persistent_worker=False` directly to `run_replay` / `run_funding_replay` to compare against one-shot worker execution. Production `LoadedStrategy.from_strategy_package(...)` keeps `persistent=False` unchanged.

Model references use the receipt descriptor documented in `CONTRACT.md` (`prediction_definition` + `prediction_receipt_*`), with optional trusted-local bundle (`bundle_path`/`bundle_id`) and `DataVersionStore` (`data_store_path`) verification. Focused executable suites cover model lineage & prospective registration (`test_strategy_package_models.py`), downstream cross-strategy risk / TCA / P19 bootstrap, parameter stability and overfitting (`test_strategy_package_receipts.py`), bounded native USD-M replay & mid-run recovery (`test_strategy_package_funding.py`), persistent vs one-shot parity (`test_strategy_package_replay.py`), and merged P22-06 discovery/CLI (`test_research_discovery.py`, `test_research_query_cli.py`, `test_financial_econometrics_runner.py`):

```sh
python -m pytest tests/research/test_strategy_package_models.py \
  tests/research/test_strategy_package_receipts.py \
  tests/research/test_strategy_package_funding.py \
  tests/research/test_strategy_package_replay.py \
  tests/research/test_strategy_package_workloads.py \
  tests/research/test_research_discovery.py \
  tests/research/test_research_query_cli.py \
  tests/research/test_financial_econometrics_runner.py \
  tests/test_worker_resource_receipts.py -q
```

Retain `prediction_candidates.parquet` and `prediction_coverage.parquet` with model receipt pins (persisted prior to replay execution so fail-closed coverage gaps remain auditable). For multi-target `PredictionReceipt` fixtures with a shared early publication timestamp, each decision session binds strictly to `payload.date == current_session_date` without fallback to prior sessions. USD-M zero-fill HOLD studies and `full` interrupted-recovery audits are verified in `test_strategy_package_funding.py` and `CODEX_FIXES_ACCEPTANCE.json` (`46c6ff60`). Supply actual package configuration, model/input identities, account and evaluation bindings to `freeze_and_register`; its `WAITING` state is not an independent observation. For downstream analysis, call `consume_replay` with the original inputs and an independent account `run_id`, map evaluations into P19 parameter surfaces via `surface_row_from_replay`, and invoke `analyze_replays` with explicit weights, analysis clock, and (only when a genuine search ledger exists) `SearchEvidence`. Missing original-order lifecycle facts remain `DATA_LIMITED` / `UNKNOWN`.

Large-panel loading measurements (`500` symbols × `252` sessions = `126,000` rows Parquet: `0.101 s` single-process, `0.183–0.189 s` per independent worker) are recorded in `PERFORMANCE_FOLLOWUP.json`; shared-memory panel loading remains deferred to P22-02 batch studies.
