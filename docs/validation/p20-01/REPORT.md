# P20-01: standard features and model datasets

## Public input contract

`FeatureRequirement` in `factorlab.models.factory` is the model-facing contract.
`ordered_columns` is authoritative and must match the builder's ordered factor
pins. `representation="tabular"` yields `[batch,feature]`; `"sequence"` yields
`[batch,time,feature]`, with `sequence_length` calendar positions ending at the
sample endpoint. Supported dtypes are float32 and float64. `calendar_id` must
match the builder calendar identity.

`HistorySampler(source, calendar=..., requirement=...)` accepts a keyed frame or
an existing `PartitionedDataset`. `sample(keys, role=..., decision_times=...)`
returns `InputBatch(values, mask, keys, history_dates, role)`. Keys preserve caller
order; time runs oldest to newest. `mask=True` means finite and available.
Unavailable values and missing calendar observations become NaN. Padding before
the calendar has NaT history dates. No fill or cross-security history is allowed.
`batches` bounds the requested history union by batch size. Partition reads use
existing verified `read_dates`; a complete intersecting partition is decoded.

An `availability_column` requires explicit decision times and masks observations
published after the decision. Without that column, the caller declares that all
source feature observations are available at their calendar endpoints. Input
roles are train, validation, test and inference; labels are not sampler inputs.
Training-label maturity remains an explicit fitting-boundary responsibility.

```python
req = FeatureRequirement(
    ("Alpha158_MA5",), "mask", "reject", False,
    representation="sequence", sequence_length=20, calendar_id="governed-calendar",
)
batch = HistorySampler(source, calendar=calendar, requirement=req).sample(
    [(calendar[-1], "A")], role="test",
)
```

Alpha360 is a separate tabular representation: CLOSE, OPEN, HIGH, LOW, VWAP and
VOLUME blocks, each with lags 59 down to 0. Its historical prices are divided by
the endpoint close. Reshaping its 360 columns does not produce generic raw-price
sequence inputs.

`DatasetBuildOptions.feature_requirement` and `.field_semantics` opt into identity
schema `FACTORLAB_DATASET_REGISTRY_V2_2`. Unextended builds retain V2.1 bindings.
`FieldSemantics` records field source, units, price basis, statistical scope,
availability and missing policy. True VWAP must name provider-traded VWAP or a
verified amount/volume convention; HLC3 is not a VWAP source. Declarations do not
confer financial admission.

`winsorization="none"` preserves raw numerical features and still emits the
existing `raw_` columns. Legacy preprocessing defaults remain unchanged.

## Training-fitted preprocessing

`factorlab.dataset.preprocessing.TrainFittedPreprocessor` provides explicit
train-only fit and frozen transform, with JSON state bound to the dataset and
training-key identities. Reload requires both identity pins. Select this
processor explicitly: do not inadvertently duplicate Ridge's existing scaler.
The fitting boundary is explicit and inclusive for mature labels:

```python
processor = TrainFittedPreprocessor.fit(
    dataset, role="train", training_keys=train_keys, features=ordered_features,
    decision_cutoff=fold_decision, mature_label_boundary=label_boundary,
)
processor.save(state_path)
restored = TrainFittedPreprocessor.load(
    state_path, expected_dataset_identity_hash=processor.dataset_identity_hash,
    expected_training_key_hash=processor.training_key_hash,
)
validation_values = restored.transform(validation_frame)
```

Dataset slices must retain the pinned dataset identity in their attrs. Fit
rejects missing or immature exit dates and all-missing training columns. State
contains ordered columns, finite-only means/population scales, training-key
identity and cutoff/maturity boundaries. Constant columns use unit scale after
centering. Transform never updates fitted statistics.

## Implementation and evidence

Implemented: ordered standard catalogs, trusted numerical kernels, Registry V2
integration, standard-feature partition execution, model input geometry,
calendar-aligned sampling, availability masks, field declarations, raw-feature
preprocessing mode and persisted training-fitted preprocessing.

Initial sampler tests: 4 passed in 4.20 seconds. The combined new functionality
tests passed 24 tests in 6.24 seconds. Standard features, train preprocessing,
sampling, existing Registry V2 and existing partitioned dataset regressions
passed 87 tests in 110.81 seconds using the existing Python 3.13 research
environment. Numerical reference and actual-data acceptance results follow.

## Qlib numerical differential

Reference: Qlib v0.9.7, commit
`da920b7f954f48ab1bb64117c976710de198373e`. The isolated oracle uses the local
reference Python loader/operators and existing compiled rolling extensions.
Production execution imports no Qlib. Reproduce with:

```sh
REFERENCE_PYTHON -I tools/validation/p20_01_qlib_oracle.py \
  --qlib-source QLIB_SOURCE --output FRESH_ORACLE_DIRECTORY
PYTHONPATH=src python tools/validation/p20_01_compare.py \
  ORACLE_DIRECTORY/float32.npz ORACLE_DIRECTORY/float64.npz \
  --output docs/validation/p20-01/qlib-differential.json
```

Fixtures contain 150 sessions and five independent securities, including gaps,
missing cells, zeros, constant and near-constant inputs. Input dtype is retained
inside arithmetic; intermediate operations are not universally forced to float64.
The raw operator results are compared separately from Qlib's final float32
provider conversion. Full per-column errors and NaN/Inf masks are recorded in
[qlib-differential.json](qlib-differential.json).

| Comparison | Result at rtol=1e-6, atol=1e-8 |
|---|---|
| float32 Alpha158 | All 158 columns within tolerance |
| float32 Alpha360 | All 360 columns exact |
| float64 Alpha360 | All 360 columns exact |
| Both dtypes/presets | Zero NaN, positive-Inf or negative-Inf mask mismatches |
| float64 Alpha158 | One WVMA5 value explicitly incompatible; remaining values within tolerance |

The incompatible WVMA5 value occurs after five consecutive zero weighted-volume
observations. FL returns zero; the reference returns 204504778.34595048, consistent
with a residual rolling-standard-deviation error amplified by the `1e-12`
denominator. This numerical artifact is not emulated. The compatibility version
therefore does not claim universal bitwise equality across pandas environments.
Other float64 nonexact-family maximum absolute errors are BETA 4.965e-14,
RSQR 5.331e-10, RESI 9.819e-14, CORR 5.180e-12, CORD 3.201e-11 and VSTD 2.842e-14.

Qlib semantics intentionally differ from discovery-ast-v1: partial rolling
windows (`min_periods=1`), ordinary division, NaN-propagating elementwise
Greater/Less extrema, first-loaded-observation Ref(0), sample standard deviations,
position-preserving regression across missing values and near-constant correlation
and R² masks. Standard definitions are a fixed trusted catalog; none of these
operators or constants expands the discovery language.

The subsequent contract/Registry dataset/model factory run passed 487 tests in
66.23 seconds, including exact dense/partitioned complete Alpha360 equality.

## Causality and regression

The final standard-feature, Registry integration, sampler, train-preprocessor,
P19-02 causal-invariant, legacy fourteen-factor and partitioned-WFO run passed
**155 tests in 106.75 seconds**; [causal-regression.xml](causal-regression.xml)
records the result. The timezone-aware available-at sampler run passed five
tests in 2.64 seconds. These runs overlap with the earlier 87/487-test runs and
must not be added together as a unique-test count.

Coverage includes missing sessions, missing values, different security histories,
future replacement/truncation, cross-security isolation, preserved feature order,
legal pre-segment history, exact full-Alpha360 dense/partition equality, held-out
preprocessor independence, maturity rejection and persisted-state roundtrip.

## Actual-data coverage and bounded computation

The existing P6 governed research-input adapter consumed the immutable CSMAR
TRDNEW_Dalyr candidate, retaining its RAW exploratory qualification. Source units
are CNY/share for OHLC and shares for volume. The selected 13 securities have
source-qualified uninterrupted intervals over 2015-01-05 through 2018-12-28.
This is a retrospective survivor subset, not a historical member universe.
The declared calendar contains observed security sessions only. Historical
provider available-at is unknown; this run does not establish PIT or HFQ
admission. Adjusted close is not consumed, and no VWAP proxy is synthesized.

Input bars identity:
`795d567e6ae3af6d96c7ab454f2dae4ca6f07f3cb481a934327a1b3c10d90611`.
The aggregate [real-study-summary.json](real-study-summary.json) binds source
manifest, dataset content, configuration, coverage and measured results. Raw
vendor observations, predictions and account rows remain in local artifacts.

| Library | Complete catalog | Actual calculable subset | Missing requirement |
|---|---:|---:|---|
| Alpha158 | 158 | 157 (99.37%) | VWAP0 |
| Alpha360 | 360 | 300 (83.33%) | All 60 VWAP columns |

The implementation contains the complete catalogs; the actual-data results are
explicitly subsets, not complete standard-library coverage.

Measured on 12,675 source observations, single-process execution:

| Preset subset | Securities per partition | Partitions | Seconds | Stage RSS MiB |
|---|---:|---:|---:|---:|
| Alpha158, 157 columns | 2 | 7 | 6.514 | 198.24 |
| Alpha158, 157 columns | 8 | 2 | 4.226 | 211.36 |
| Alpha360, 300 columns | 2 | 7 | 0.776 | 211.12 |
| Alpha360, 300 columns | 8 | 2 | 0.740 | 240.40 |

Both partition sizes produced exactly equal values and column order. These are
whole-security history compute partitions; output concatenation and the existing
WFO training matrix are dense, not a streaming-estimator claim. Complete
Alpha360 disk-backed Registry execution is covered separately by the exact
360-column dense/partition regression. The measured process-lifetime peak Windows
working set was **500.79 MiB** (525,111,296 bytes), including input loading,
feature computation, training and account execution. This is a process high-water
mark, not the maximum of the stage RSS samples.

## Ridge WFO and complete account replay

The real-data acceptance path used the **300-column Alpha360 RAW-computable
subset**, followed by the existing `WalkForwardRunner`, Ridge model and
`AShareExecutionBacktester`. Full 59-observation warmup precedes the 2016–2018
research interval. The fixed expanding schedule uses 12 training months,
3 validation months, 3 test months, 3-month steps and five-day purge/embargo.
Ridge alpha is fixed at 1.0; this is chain validation, not parameter research.
The target is next observed open to sixth observed open RAW return, not an
HFQ/excess-return label. Execution uses the existing A-share fees and next-open
path, with source status/ST flags. The reference curve is one source security,
explicitly not a market benchmark.

- Model dataset: **9,425 rows**, all 300 selected features finite after warmup.
- WFO: **6 folds**, **4,784 OOS predictions**, 35.664 seconds.
- Full-account replay: **368 NAV rows**, **407 trades**, **1,104 position rows**,
  **44 rejection rows**, 0.637 seconds.
- Cash plus marked positions reconciles with account value to maximum absolute
  error **2.33e-10**; cumulative cash-flow error **1.81e-9**; normalized NAV
  error **0**. Executions follow signals, lots are multiples of 100 shares and
  cash stays nonnegative.
- End-to-end wall time: **49.082 seconds**.

Reproduction uses the existing qualified candidate and immutable source snapshot:

```sh
python -I tools/validation/p20_01_real_study.py \
  --candidate GOVERNED_RESEARCH_INPUT --source IMMUTABLE_SOURCE \
  --output FRESH_LOCAL_ARTIFACT_DIRECTORY
```

The local outputs retain fold summaries, fit audit, predictions, signals,
trades, positions, rejections, target comparison and NAV. They do not become
new production data services or replace the formal cross-framework financial
comparison assigned to P20-R01.

Draft integration PR: [#365](https://github.com/Wind-Maker1001/FactorLab/pull/365).
