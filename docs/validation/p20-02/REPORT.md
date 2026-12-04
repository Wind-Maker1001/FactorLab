# P20-02: model training contracts and neural baselines

## Training and artifact semantics

The existing model catalog, train-only WFO, calendar-aligned sampler,
train-fitted preprocessing and forward bundle lifecycle are extended rather
than replaced. `legacy-v1` retains its parameter identities; `training-v1`
adds explicit Ridge/LightGBM/XGBoost training options, and `neural-v1` adds
MLP/GRU. Generic weights normalize to mean one, preserving Ridge's regularization
scale; direct legacy fits retain native weight semantics. Unsupported explicit
options fail rather than being ignored.

Validation selects checkpoints and candidates. Test only consumes the frozen
selected state, with no automatic Train+Validation refit. Neural state is
JSON metadata plus tensor-only state_dict, reconstructed on CPU independently
of the original Python object. Forward neural bundles use format 3; legacy
format 2 remains supported. Trusted pre-training-v1 table-model pickle states
have explicit migrations preserving their original preprocessing defaults.

Ridge and LightGBM changes selectively reuse upstream commit
`81e1d3e55be82bbe119b165786eaf02812bddf6e`; its research dispatch and benchmark
workers are not dependencies. Qlib reference revision is
`da920b7f954f48ab1bb64117c976710de198373e` (MIT). That checkout contains
`pytorch_nn.py`, not `pytorch_mlp.py`. The neural implementation independently
composes standard PyTorch modules; no Qlib source was copied or modified.

## Frozen study and input qualification

Protocol: [`configs/research/p20_02_neural.json`](../../../configs/research/p20_02_neural.json).
Its SHA-256 is `b74cd443d542003864b9996d4df3464f02283faf95f4347b95f0dd331ccd0b52`.
The six Alpha158 inputs are KMID, KLEN, ROC5, MA5, STD5 and HIGH0. The raw-open
label runs from the next observed open to the sixth subsequent observed open.
The endpoint period starts in 2016; original 2015 history remains available to
the sampler. Expanding splits use 12 training months, 3 validation months,
3 Test months, step 3 months, purge 5 and embargo 5 sessions.

Before Test execution the candidate family was fixed:

- MLP: hidden widths (32,16), ReLU, dropout 0.1.
- GRU: 20 calendar sessions, hidden width 16, one recurrent layer and output
  dropout 0.1. Each sample/fold starts with an independent zero hidden state.
- Both: seeds 7/19, learning rate 0.001, maximum 30 epochs, validation patience
  5, batch size 256, one requested training thread.
- Ridge and LightGBM: one bounded default training-v1 control each, seed 7.

Sequence preprocessing gives each unique legally visible
(date,symbol,feature) history observation equal weight; overlapping windows do
not increase its weight. Missing standardized inputs are zero with separate
per-feature availability channels, yielding 2F network channels. Endpoint loss
weights do not weight preprocessing observations. No Alpha360 flatten/reshape
or cross-security fill is used. CPU retains fold arrays; GPU receives only
minibatches. Partitioned WFO still materializes fold data and is not a streaming
trainer.

The real-input path reuses the P20-01 ResearchInputAdapter and full A-share
account engine. Input dataset identity is
`02261538d3e1b252625a6bf84e1c7f99bef06fc836975894c8ef5796b39b8755`.
The source remains RAW exploratory historical reuse, with retrospective universe
selection, unverified historical PIT/availability and corporate-action
qualification, and historical cost qualifications. Status remains
`PIT_UNVERIFIED / HFQ_UNVERIFIED / FORMAL_ADMISSION_BLOCKED / NO LIVE MONEY`.
Seeds and CPU/GPU reruns are not independent historical observations.

## Real execution and resources

Every job completed six folds, 4,784 Test predictions and a 368-session complete
account ledger. Account execution uses top 3, minimum cross-section 5 and the
existing A-share fee schedule. Aggregate evidence, artifact identities,
checkpoint epochs, replay errors and actual training clocks are in
[`evidence.json`](evidence.json). Raw bars, predictions and account rows remain
in the local qualified research storage.

|Device|Model|Seed|WFO wall s|Process CPU s|Process lifetime peak MiB|CUDA peak MiB|Six artifacts KiB|Final normalized NAV|
|---|---|---:|---:|---:|---:|---:|---:|---:|
|CPU|MLP|7|11.279|60.172|917.36|—|37.74|1.283828|
|CPU|MLP|19|7.807|54.609|926.69|—|37.33|0.843661|
|CPU|GRU|7|21.811|78.844|975.01|—|47.98|0.693800|
|CPU|GRU|19|25.032|81.594|979.07|—|48.92|1.118672|
|CPU|Ridge|7|5.129|5.016|220.88|—|19.86|0.788911|
|CPU|LightGBM|7|5.768|5.672|249.93|—|1668.04|0.894829|
|CUDA|MLP|7|12.787|12.625|1254.26|16.42|37.77|1.418306|
|CUDA|MLP|19|10.043|9.813|1263.25|16.42|37.93|0.884725|
|CUDA|GRU|7|15.575|63.563|1352.75|34.08|47.97|0.765857|
|CUDA|GRU|19|17.662|69.156|1356.14|34.09|48.85|0.953131|

Wall/CPU measurements cover training plus WFO sampling, selection, diagnostics,
prediction and persistence, not an isolated optimizer kernel. Windows peak
working set is the lifetime process high-water mark, not a per-job allocation.
CUDA numbers are PyTorch peak allocated tensor bytes, not total device/driver
memory. CPU controls were resumed in a fresh process after the initial failure;
CUDA study controls reproduce the same NAVs. CPU library execution may use
additional native threads outside the optimizer's requested thread setting.
For this small workload CUDA did not accelerate MLP; it shortened GRU WFO time.

Across all ledgers, maximum cash-plus-positions residual was 2.33e-10,
cash-flow residual below 2e-9, and normalized-NAV reconciliation error zero.
The four CPU neural jobs produced 380–396 trades except GRU seed 7's 378;
the CUDA neural jobs produced 377–398 trades. These are full cash/position/order
execution results, not adjusted-price label-return substitutes.

All 48 neural checkpoints were independently loaded on CPU and replayed against
all their original frozen Test scores, including CPU-trained artifacts that
predated the script's initial reload hook. Batch size 7 was also compared with
default prediction batches. CPU replay uses rtol 1e-5 / atol 1e-7. The initial
CUDA-to-CPU check at that same tolerance exposed float32 device arithmetic
errors up to 1.073e-6; the explicit cross-device absolute tolerance is 2e-6
(rtol unchanged). This numerical difference is retained, not reported as exact
cross-device equality. No model was retrained for replay. Full-fold CPU inference
for 767–832 rows took 0.000526–0.009672 seconds. Thirty of 48 fits stopped before
30 epochs; selected epochs ranged from 4 to 30, and every recorded best epoch
was the minimum validation-loss epoch. LightGBM control best_iteration=0 means
native early stopping was disabled, not a one-tree fit.

Actual UTC training start/completion/availability times in artifacts are in
2026; historical cutoffs remain in 2017–2018. They are not backdated live
availability claims. Later provenance enrichment adds consumed-input hashes,
windows and explicit fitted statistics to newly created artifacts; existing
study checkpoints are preserved as originally written. Their study-level data
identity and per-checkpoint identities remain attached to the evidence.

## Attempts, regressions and reproduction

The first CPU attempt completed four neural jobs then failed saving the Ridge
control: attached ModelSpec immutable mappingproxy parameters were not picklable.
ModelSpec now reconstructs its immutable snapshot on unpickle. Resume retained
all four completed neural jobs and executed only unfinished controls. A fresh
CUDA study used the same fixed family. No architecture/seed search was added.

The focused regression suite covers legacy factory identities, external
preprocessing, weights/index alignment, native tree checkpoint semantics,
unique-history statistics, lazy PyTorch import, best-state restoration,
standalone reload, failed refit, dense/partitioned sampler agreement,
pre-segment history consumption, future/Test-label causal invariants, shared
WFO diagnostics and legacy/neural forward bundles. An initial combined run had
937 passes and four failures: three legacy-signature assertions needed to
exclude explicitly versioned new options; the fourth found acceptance of an
empty numeric parameter list. Sequence parameter containers are now restricted
to nonempty hidden_layers. The final broad run passed 941 tests in 72.26 seconds;
three newly added migration fixtures failed because they used positional rather
than keyword-only feature arguments. After correcting those fixtures, migration,
neural forward and training-request tests passed 9/9 in 5.34 seconds (six overlap
the broad run). All 944 distinct selected tests have passing results. The two
sklearn imputer feature-name warnings do not alter predictions.

Environment: Windows 11, Python 3.14.0; torch 2.14.1+cu126, numpy 2.3.4,
pandas 2.3.3, scikit-learn 1.7.2, LightGBM 4.6.0, XGBoost 2.1.4.
GPU: NVIDIA RTX 2070 8 GiB, driver 617.42; actual native CUDA GRU forward/backward
executed successfully. The optional research-neural extra preserves the project
Python >=3.13,<3.15 constraint. CUDA wheel installation used:

```sh
"$RESEARCH_PYTHON" -m pip install --only-binary=:all: torch --index-url https://download.pytorch.org/whl/cu126
"$RESEARCH_PYTHON" -I tools/validation/p20_02_real_study.py --candidate "$CANDIDATE" --source "$SOURCE" --output "$NEW_CPU_OUTPUT" --device cpu
"$RESEARCH_PYTHON" -I tools/validation/p20_02_real_study.py --candidate "$CANDIDATE" --source "$SOURCE" --output "$CPU_OUTPUT" --device cpu --resume
"$RESEARCH_PYTHON" -I tools/validation/p20_02_real_study.py --candidate "$CANDIDATE" --source "$SOURCE" --output "$NEW_GPU_OUTPUT" --device cuda:0
"$RESEARCH_PYTHON" -I tools/validation/p20_02_real_study.py --candidate "$CANDIDATE" --source "$SOURCE" --output "$CPU_OUTPUT" --verify-only
"$RESEARCH_PYTHON" -I tools/validation/p20_02_real_study.py --candidate "$CANDIDATE" --source "$SOURCE" --output "$GPU_OUTPUT" --verify-only
```

The broad regression command was:

```sh
"$RESEARCH_PYTHON" -m pytest tests/research/test_training_request.py tests/research/test_tree_training_contract.py tests/research/test_sequence_preprocessing.py tests/research/test_neural_models.py tests/research/test_neural_walk_forward.py tests/research/test_neural_forward_bundle.py tests/research/test_model_external_contract.py tests/research/test_training_pickle_migration.py tests/research/test_model_factory.py tests/research/test_model_factory_legacy_adapter.py tests/research/test_model_factory_positional_compat.py tests/research/test_model_factory_reference_compat.py tests/research/test_walk_forward_factory_equivalence.py tests/research/test_walk_forward_stage_diagnostics.py tests/research/test_partitioned_walk_forward.py tests/research/test_forward_model_bundle_phase4.py tests/research/test_causal_invariants.py tests/research/test_dataset_preprocessing.py tests/research/test_model_history_sampling.py -q
"$RESEARCH_PYTHON" -m pytest tests/research/test_training_pickle_migration.py tests/research/test_neural_forward_bundle.py tests/research/test_training_request.py -q
```

The retained results do not establish a stable predictive or net-financial
advantage. Seed/device variability and losing runs remain visible; engineering
completion does not authorize financial admission or deployment.
