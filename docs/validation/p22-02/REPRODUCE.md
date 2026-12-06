# Reproducing component studies

Implementation wheel source: `38e8b1ac29998ed4bca4c0b67cadc9d85347f0d2`.
Use Python 3.14 with the repository's pinned research dependencies. Build from the
commit rather than copying a working source tree into the installation:

```bash
python tools/research/build_research_wheel.py \
  --commit 38e8b1ac29998ed4bca4c0b67cadc9d85347f0d2 --output "$WHEEL_OUTPUT"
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
  --output "$PREPARED" --commit 38e8b1ac29998ed4bca4c0b67cadc9d85347f0d2 \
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

Targeted source checks:

```bash
python -m pytest tests/research/test_strategy_components.py \
  tests/research/test_historical_reuse.py -q
```

TODO: Add measured installation receipts, actual historical input qualification,
financial artifact comparisons, stage/resource measurements and P19/P21 commands
from the completed acceptance campaign.
