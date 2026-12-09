# Research orchestration dependency ownership

## Measured change

Base: `d962206a` (R03 and R09 merged). Implementation: `3f68c0112e7fbda80f3becb1cbc7fa49408e3b76`.

| research_batch component | Before | After |
| --- | ---: | ---: |
| Modules, including deferred imports | 77 | 32 |
| Unique directed internal edges | 221 | 80 |
| Modules, top-level imports only | 1 | 1 |
| Internal edges, top-level imports only | 0 | 0 |

The reduction is 45 modules and 141 internal edges. Component contraction removes unchanged edges between modules that are no longer strongly connected; this is not a claim that 141 import statements were deleted. Historical 42-module/107-edge measurements describe an older revision, not this base.

`measure_architecture.py` uses the R06-A measurement implementation: all `src/factorlab` Python modules, UTF-8-SIG parsing, explicit resolved module imports, no synthesized parent-package initialization, TYPE_CHECKING exclusion, separate top-level/deferred graphs, Tarjan SCCs, unique directed edges. Dynamic loading is listed separately rather than treated as statically resolved. The full snapshots include package SCCs, source locations, CLI scripts and deployment commands. `scc-comparison.json` contains the Batch component memberships and internal edges.

Reproduce against a clean base checkout and the implementation checkout:

```sh
python -I docs/validation/audit-r06-b/measure_architecture.py <checkout> <snapshot.json>
```

## Ownership

| Concern | Owner | Consumers / retained surface |
| --- | --- | --- |
| Strict atomic JSON publication | `factorlab._filesystem.save` | Eight save-only sources, process supervision, Batch and dispatch; `research_batch.save` remains importable |
| Positive numeric input validation | `research_contracts.positive` | Contracts and manifest parsing; `research_tasks.positive` remains importable |
| Entry-specific comparison eligibility | `research_contracts.COMPARISON_CAPABILITIES` / `comparison_capability` | Tracker and task discovery; original tasks exports retained |
| 256 KiB summary/verification budget | `research_contracts.SUMMARY_BYTES` | Record producer and Catalog consumer; Catalog constant remains importable |
| Registration, execution and placement | Existing tasks / Batch / dispatch | No replacement registry, Runner or Tracker |

The eight save-only sources remain in place: credit risk, cross-strategy, financial econometrics, fixed income, market economics, model drift, process supervision and strategy component studies. Dispatch still imports `run_batch` and `unpack_results`; moving its save import is not complete dispatch decoupling.

The save body retains strict JSON, two-space indentation, default ASCII escaping, trailing platform text newline, UTF-8, fixed sibling `.tmp`, replace publication and exception propagation. The existing fsync writer has different temporary-file and failure semantics and is not substituted. No parent directory creation, retries or persistence framework were added.

## Remaining coupling

- **Legitimate orchestration:** dispatch calls Batch and unpacks its artifacts; maintenance research calls Batch and checks installed identity. The CLI exposes Batch, dispatch, discovery and Catalog operations. These edges are not lower-level persistence dependencies.
- **Input/registration coupling:** task validation invokes existing workload-specific input validators; workloads use task-owned path and panel helpers. Examples are `research_tasks ↔ market_economics` and `research_tasks ↔ model_benchmark_workloads`. TODO: separate pure path/panel parsing from registration when its complete caller and validation closure is addressed. Retaining these helpers avoids broadening this change into all domain input contracts.
- **Discovery/projection coupling:** Catalog calls existing discovery result projections; discovery also exposes entry capability and admission metadata. Catalog does not directly import a concrete workload, but this shared discovery module retains a transitive path to workload validators. TODO: separate bounded result projections from admission discovery before claiming a workload-independent Catalog import closure. Reimplementing projections here would duplicate R09 evidence/budget rules.
- **Existing computation/validation pairs:** grid parameter study and validation remain mutually dependent. Strategy package execution also reaches maintenance orchestration through model/prospective preparation. TODO: separate those computation and lifecycle responsibilities in their own bounded changes; they are not required to move JSON or evidence contracts.

The remaining 32-module component is therefore reported, not hidden through lazy imports or represented as acyclic. Tracker itself no longer reads comparison policy from task registration, and records no longer read their byte budget from Catalog.

## Validation

- `targeted-tests.xml`: 309 passed. Covers strict save bytes/failures; registered Batch and parallel dispatch; timeout, task failure and summary-budget isolation; discovery; entry-specific comparison, evidence gaps, strict-reuse refusal and bounded verification; freshness, recovery and resume; credit, fixed-income, market and allocation consumers.
- `econometrics-catalog-tests.xml`: 24 passed with declared econometrics extras installed. Covers the econometrics consumer and Catalog discovery contracts.
- `installed-domain-tests.xml`: 26 passed against the installed wheel from an external working directory, covering all four formal credit, fixed-income, econometrics and market consumers with their declared research extras.
- `installed-wheel.json`: commit-pinned non-editable wheel, CPython 3.14, launched with isolated Python from outside the source checkout. A fixed-income manifest runs a missing-output task followed by CONTROLLED and DATA_LIMITED tasks: FAILED / SUCCEEDED / SUCCEEDED. Original Tracker contains both successful terminal records; original Catalog discovers all six start/terminal receipts. Strict reuse remains unsupported. The wheel contains the existing Colab controller and resource sampler.
- `test_research_save.py` compares actual bytes and failure states against the previous implementation: overwrite, nested/Unicode values, nonfinite and nonserializable values, write errors and failed replacement.

Initial regression runs exposed outdated test doubles: two wrote invalid JSON into declared JSON outputs; the worker dependency test omitted cross-strategy input bindings; the econometrics lifecycle test omitted declared outputs. The fixtures now satisfy the existing contracts without relaxing assertions. Initial numerical validation also identified missing statsmodels/Parquet dependencies; final econometrics evidence uses the complete declared extra set.

The implementation commit received an independent correctness review of all 19 changed files and enclosing call sites, including compatibility exports and persistence failure behavior; no findings were reported.

### Commands

```sh
# Run in a Python >=3.13,<3.15 environment with the corresponding existing extras.
PYTHONPATH=src python -m pytest -q \
  tests/research/test_research_save.py tests/research/test_research_batch.py \
  tests/research/test_registered_research.py tests/research/test_research_dispatch.py \
  tests/research/test_research_dispatch_parallel.py tests/research/test_research_discovery.py \
  tests/research/test_research_catalog_comparison.py tests/research/test_research_catalog_reuse.py \
  tests/research/test_research_catalog_freshness.py tests/research/test_research_recovery.py \
  tests/research/test_research_resume_integration.py tests/research/test_credit_runner.py \
  tests/research/test_fixed_income_workflow.py tests/research/test_market_economics_runner.py \
  tests/research/test_cross_strategy_workloads.py
PYTHONPATH=src python -m pytest -q tests/research/test_financial_econometrics_runner.py tests/research/test_research_catalog.py
python tools/research/build_research_wheel.py --commit 3f68c0112e7fbda80f3becb1cbc7fa49408e3b76 --output <new-wheel-directory>
python -m pip install '<wheel>[research,research-econometrics,research-portfolio]'
python -I tools/research/prepare_fixed_income.py --commit 3f68c0112e7fbda80f3becb1cbc7fa49408e3b76 --output <new-input-directory>
# Copy installed_acceptance.py outside the checkout, change to the prepared input
# directory, then run the installed interpreter without PYTHONPATH:
python -I <external-script>/installed_acceptance.py <new-input-directory> <evidence.json>
```

## Historical identity

Historical receipts are not rewritten. Changed source bytes establish a new implementation identity; frozen contracts remain reproducible through their original commit and installation artifact. Catalog source locators are not moved, and path changes are not treated as lossless historical relocation. No generic sample hash or worker provenance is introduced.
