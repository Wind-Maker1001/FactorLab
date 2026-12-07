# Reproducing component studies

Implementation wheel source: `4dad7409b5451335396848f28ecc54230073b89f`.
Use Python 3.14 with the repository's pinned research dependencies. Build from the
commit rather than copying a working source tree into the installation:

```bash
python tools/research/build_research_wheel.py \
  --commit 4dad7409b5451335396848f28ecc54230073b89f --output "$WHEEL_OUTPUT"
python -m venv "$ENVIRONMENT"
"$ENVIRONMENT/Scripts/python" -m pip install "$WHEEL_OUTPUT"/*.whl
```

`INPUTS` must contain an admitted replay definition and its named JSON inputs.
Historical reuse additionally requires the dual-clock inputs and provenance in
[CONTRACT.md](CONTRACT.md). A downloaded response with HTTP 200 is not sufficient:
null dividend rows, subscription pages and incomplete action histories do not
qualify. Keep restricted raw market inputs outside the repository.

```bash
"$ENVIRONMENT/Scripts/python" -I tools/research/p22_02_study.py prepare \
  --inputs "$INPUTS" --source examples/strategy_package_research \
  --output "$PREPARED" --commit 4dad7409b5451335396848f28ecc54230073b89f \
  --symbols MSFT COST PEP --calendar-id "$CALENDAR_VERSION"
export FACTORLAB_RESEARCH_STRATEGY_ROOT="$PREPARED/releases"
"$ENVIRONMENT/Scripts/python" -I tools/research/p22_02_study.py run \
  --plan "$PREPARED/study-plan.json" --output "$SEQUENTIAL" --workers 1
"$ENVIRONMENT/Scripts/python" -I tools/research/p22_02_study.py run \
  --plan "$PREPARED/study-plan.json" --output "$PARALLEL" --workers 3
```

The operator explicitly authorizes the release root; preparation does not grant
strategy execution trust. Output directories must be fresh. Compare the complete
candidate ledgers, not only successful candidates or terminal NAV. Retain the
original plan and all Runner/Tracker outputs for each execution.

For the bounded performance supplement, freeze the same two configurations before
execution with `prepare --candidate-ids variant_00 variant_23`. Use the full input
panel and unchanged output level. Run the arms consecutively, not concurrently:

```bash
"$ENVIRONMENT/Scripts/python" -u -I tools/research/p22_02_measure.py \
  --plan "$REPRESENTATIVE/study-plan.json" --output "$MEASURE_SEQUENTIAL" --workers 1
"$ENVIRONMENT/Scripts/python" -u -I tools/research/p22_02_measure.py \
  --plan "$REPRESENTATIVE/study-plan.json" --output "$MEASURE_PARALLEL" --workers 2
```

The measurement samples simultaneous RSS over the coordinator's process tree at
0.25-second intervals. It is a sampled peak, not the sum of per-process peaks or
an allocator high-water mark. Any elapsed ratio applies only to this frozen
representative subset. No synthetic delay or repeat of the full 24-candidate
sequential campaign is needed.

Installed component Runner acceptance uses the existing explicit wheel selector.
After installing a wheel built from `$COMMIT` into the isolated environment:

```bash
FACTORLAB_ROUND2_WHEEL_COMMIT="$COMMIT" \
  "$ENVIRONMENT/Scripts/python" -I -m pytest -o pythonpath= \
  tests/research/test_component_installed_runner.py -q
```

Without the selector, source-tree runs explicitly skip this wheel-only test.
With it, missing build identity, a different embedded commit or source imports
fail acceptance rather than silently skipping.

Targeted source checks:

```bash
python -m pytest tests/research/test_strategy_components.py \
  tests/research/test_historical_reuse.py -q
```

The measured 24-candidate campaign used commit
`9e8221b436b38e3f00efe9b12f285714c794ee82`; the newer wheel above includes
risk-cap and original-source qualification fixes. Do not attribute the earlier
performance measurement to the newer wheel. Both installed diagnostics and
component counterexamples use isolated `python -I` imports from site-packages.

```bash
"$ENVIRONMENT/Scripts/python" -I tools/research/p22_02_compare.py \
  --left "$SEQUENTIAL" --left-ledger financial-results.json \
  --right "$PARALLEL" --output "$COMPARISON"
"$ENVIRONMENT/Scripts/python" -I tools/research/p22_02_surface.py \
  --prepared "$PREPARED" --results "$SEQUENTIAL" \
  --ledger financial-results.json --output "$SURFACE"
"$ENVIRONMENT/Scripts/python" -I tools/research/p22_02_diagnostics.py \
  --prepared "$PREPARED" --results "$SEQUENTIAL" --output "$DIAGNOSTICS"
```

`financial-results.json` is the explicitly recovered financial ledger of this
campaign, not a default substitute for failed attempts. Preserve its original
outer-dispatch ledger and bundle recovery evidence. For an unrecovered campaign,
compare the original ledgers instead. Historical input qualification is detailed
in HISTORICAL_INPUT.md; measurements and their remaining TODOs are in PERFORMANCE.md.
