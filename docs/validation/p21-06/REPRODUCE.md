# Reproduction

Use Python 3.14 and the repository's pinned research dependencies. Supply the
existing P21-01 immutable Gate and Bitget stores; no acquisition is performed.
The definition pins both version IDs. Paths below are operator-selected locations.

```sh
python -m pytest tests/research/test_market_economics_math.py tests/research/test_market_economics_data.py tests/research/test_market_economics_study.py tests/research/test_market_economics_runner.py -q
python tools/research/build_research_wheel.py --commit "$COMMIT" --output "$WHEELS"
python -m pip install "$WHEEL[research]"
python -m factorlab.experiments.market_economics prepare \
  --definition configs/research/p21_06_market_economics.json \
  --gate-root "$GATE_STORE" --bitget-root "$BITGET_STORE" \
  --commit "$COMMIT" --output "$NEW_INPUTS"
factorlab-research validate --manifest "$NEW_INPUTS/manifest.json"
factorlab-research plan --manifest "$NEW_INPUTS/manifest.json"
factorlab-research local --manifest "$NEW_INPUTS/manifest.json" --output "$NEW_RESULTS"
python docs/validation/p21-06/acceptance.py --study "$STUDY_JSON" --output "$NEW_SUMMARY"
```

`COMMIT` must be the full implementation SHA installed in the research wheel.
Run installed acceptance outside the source checkout with `PYTHONPATH` unset.
Use new output directories for each immutable execution. `STUDY_JSON` identifies
the carry-economics task's study artifact within the runner output. Preserve the
runner's environment, task report and tracker beside the detailed artifact.

The checked-in summary excludes market rows. Acceptance checks pinned row/event
counts, retained unknown historical cashflows, native NAV/funding closure and
price/FX child decompositions. Fraction-based tests independently verify linear
and inverse formulas; fixed-event tests cover missing/asynchronous settlements,
settlement-before-execution ordering, observed marks and historical qualification.
