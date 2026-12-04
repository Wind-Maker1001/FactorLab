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

## Implementation and evidence

Implemented: ordered standard catalogs, trusted numerical kernels, Registry V2
integration, standard-feature partition execution, model input geometry,
calendar-aligned sampling, availability masks, field declarations, raw-feature
preprocessing mode and persisted training-fitted preprocessing.

Initial sampler tests: 4 passed in 4.20 seconds. The combined new functionality
tests passed 24 tests in 6.24 seconds. Standard features, train preprocessing,
sampling, existing Registry V2 and existing partitioned dataset regressions
passed 87 tests in 110.81 seconds using the existing Python 3.13 research
environment. Numerical oracle and governed-data research evidence are pending. This
report will record measured results and reproducible invocations as they run.

TODO: complete Qlib runtime differential evidence, actual-data coverage and
partition-size resource measurements, and Ridge WFO/full-account acceptance run.
