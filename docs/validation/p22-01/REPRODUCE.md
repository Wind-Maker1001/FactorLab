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

## Evaluation interpretation

The replay uses existing portfolio ResearchEvaluation with benchmark returns aligned to the evaluation window. Standard output retains net NAV, trades, positions, rejections, action and execution evidence for subsequent research. Tracker binds costs, package identity, source qualification and input receipts.

The short synthetic fixture supports financial-contract and onboarding evidence only. P19 statistical-significance or prospective qualification cannot be inferred from it. Cross-strategy risk requires separately aligned net-return histories; TCA requires its execution benchmark inputs; cross-market economics requires its own scenario/cost definitions. None of those conclusions is manufactured automatically from this fixture's NAV.

TODO: add explicit lineage qualification for trained-model reference payloads and receipt adapters into the existing downstream risk/TCA/prospective studies; retained generic artifacts alone are not those studies' acceptance evidence. TODO: share immutable loaded data across independent-account workers when measuring large panels; this measurement uses separate existing Runner processes and does not claim shared-memory efficiency.
