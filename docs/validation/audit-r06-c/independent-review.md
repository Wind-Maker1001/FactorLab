# Independent correctness review

Baseline: `d962206a`. Review date: 2026-12-09.

Three independent read-only reviews covered the changed production code and its targeted validation. All three returned **zero verified new correctness defects**. Runtime validation is recorded separately in the domain evidence and test results; review conclusions below are based on diff, source and call-context inspection.

## HTTP, native publication and dependency measurement

Reviewed `factorlab._http`, SEC/exchange clients, shared market records, Binance policy/normalization adapters, the shared native publisher and all three native consumers, publication tests, and the dependency analyzer/tests.

- Transport error classification, bounded retry/request budgets, raw receipts, cached-body integrity checks and redirect rejection retain baseline behavior.
- Binance endpoint/parameter/closed-window policies remain in the Binance subclass. SEC contact identity, rate reservation, allowlist and decoding stay SEC-specific.
- Native cache keys, compiler commands, strict floating-point flags, signatures and data loading are retained. Complete private output is published by non-replacing hard link; only competing `FileExistsError` is absorbed. Corrupt cached libraries remain immutable and loader failures propagate.
- The publication test cases cover separate-process success/failure competition, corrupt output, existing-corrupt-cache reuse and publication-error cleanup.
- The graph analyzer resolves relative and delayed imports, distinguishes `TYPE_CHECKING` body from runtime `else`, deduplicates edges and computes SCCs using its documented explicit-import model.

## Factor, cache and portfolio ownership

Reviewed factor expression contracts/evaluator, candidates/registry, exploratory compatibility exports, partitioned and diagnostic callers, shared/research feature-cache entrypoints, portfolio construction/local targets and frozen-equivalence tests.

- Canonical AST classes keep one identity through compatibility exports. `DiscoveryConfig` retains field ordering and defaults; discovery-only policy remains upper-layer.
- Resource ceilings, lookback propagation, close-known panel computation and default core evaluation limits retain their effective behavior.
- Feature-cache protocol, identity binding, publication and causal-overlap logic are unchanged by relocation.
- The long-only kernel corresponds to the frozen implementation, retaining stable ordering, tie handling, floating-point operation order, holding controls and missing-value/cash policy. The frozen source is not modified.

## Statistical, configuration, data and evaluation ownership

Reviewed inference configuration, robustness/resampling and historical exports, evaluation contracts/consumers, research data adapter/active callers, and file identity consumers.

- `RobustnessOptions`/`RobustnessError` preserve the baseline definitions, including NumPy scalar normalization, integer/boolean distinctions, finite-real checks, overlap/block/minimum-observation constraints and messages. Configuration exception translation is unchanged.
- Stationary sampling retains its RNG identifier and exact algorithm. HAC, moving-block bootstrap, calendar/fold handling and hypothesis-family implementation remain unchanged.
- Moved evaluation classes/helpers preserve serialization, validation and undefined-value handling.
- `ResearchDataAdapter` preserves its baseline implementation, including PIT cutoffs, unsupported historical-knowledge rejection, SEC selection and metadata. The historical import re-exports the same class.
- Streaming `file_hash` preserves baseline chunking and bytes, and its dataset compatibility export remains available.

## Optional-YAML P2 follow-up review

Review baseline: `af883ac4`. An additional independent read-only review covered only `config/__init__.py`, `test_config_import_boundary.py`, and `optional-yaml-wheel.py`. Result: **zero verified new correctness findings**.

- Lazy lookup of the two loader exports does not recurse: unknown `loader` attribute lookup raises `AttributeError`, allowing Python's submodule import resolution. Directly returning the original functions preserves module, from-import and star-import compatibility. Configuration types remain eager exports; model imports do not load YAML.
- Fresh-process regression makes YAML unavailable and exercises representative numeric/inference work while asserting the loader remains uninitialized.
- Installed-wheel validation independently checks that PyYAML is not installed/discoverable and that FactorLab comes from the isolated venv. It then tests real numeric calculations, followed by public configuration loading after PyYAML installation.

Execution evidence: 134 focused regressions passed; both source-external installed-wheel phases passed. The initial 628-test acceptance suite was not repeated. Original review conclusions above describe the initial scope; this follow-up specifically closes the optional-dependency initialization gap identified in PR review.
