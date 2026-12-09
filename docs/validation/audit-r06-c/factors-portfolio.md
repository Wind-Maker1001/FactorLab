# Factors and portfolio core boundaries

Shared implementation extracted; targeted tests passed.

- The deterministic long-only kernel now belongs to portfolio; the frozen file and research candidate enumeration remain unchanged. This necessarily duplicates the retained frozen snapshot rather than reducing total source lines.
- Shared AST/evaluation contracts and evaluator now belong to `factors`; discovery development dates, generation and evaluation policy remain in exploratory `DiscoveryConfig`.
- Shared `FeatureCache`/`FeatureSession` now belong to `compute.feature_cache`; the research import surface and cache protocol/bindings remain unchanged.
- Inspected consumers include partitioned datasets, diagnostic preflight, factor selection, research frozen features and multi-mechanism signals. Core consumers use shared homes; upper orchestration remains upper.
- Keep configuration's existing authoritative mutable `FACTOR_REGISTRY` lookup. A separate names whitelist would duplicate or freeze that authority without improving the required boundary.

## Implemented boundaries and retained seams

- The local portfolio kernel is 65 lines, including the seven-method catalog and 56-line long-only function. It specializes the frozen algorithm's long-only branch, removing unused beta/signed-side logic. The frozen 119-line source remains retained; this is duplicated snapshot behavior, not net deduplication. Existing signed portfolio construction remains unchanged.
- `ExpressionConfig` owns only AST whitelists and evaluator resource limits. `DiscoveryConfig` retains its original field declarations and constructor ordering, development dates, generator identity and discovery/evaluation policy; both reuse shared limit validation. Exploratory contracts reexport the canonical AST/error/result classes, preserving exact-type checks across old and new import paths.
- `expression_engine` owns dimension algebra, AST validation/canonicalization and bounded calendar-dense evaluation only. Generation, candidate evaluation, publication and runners remain exploratory. The legacy engine reexports evaluator helpers and its shared clock for existing consumers.
- `dataset.partitioned` and diagnostic preflight now import the canonical core expression machinery. `validation.factor_selection` retains `DiscoveryConfig` specifically for exploratory redundancy diagnosis; replacing it with evaluator limits would change the contract rather than remove an incidental AST dependency.
- `FactorRegistrySnapshot.compute_chunked` retains its lazy convenience delegation to `dataset.partitioned.build_partitioned`. That is dataset orchestration, not a separable generic primitive; changing its public ownership is a separate API decision. The cache retains `dataset.identity` receipt sealing/hashing and `data.publication` locking, preserving stored bindings and failure semantics.

## Targeted evidence

Added parametrized exact frozen-equivalence tests for all four long-only methods, with ties, column traversal order, missing-score forced cash, zero volatility, holding/buffer/schedule/threshold/adjustment controls, gross limits and prefix causality. Existing tests cover signed neutrality/continuation, AST validation and no-fill causality, factor definitions/candidates, partitioned execution and persistent/incremental feature caching.

Validation command:

```text
python -m pytest -q tests/research/test_cross_sectional_portfolios.py tests/research/test_factor_discovery_engine.py tests/research/test_factor_discovery_generator.py tests/research/test_factor_registry_v2.py tests/research/test_factor_candidates.py tests/research/test_research_feature_cache.py tests/research/test_partitioned_dataset.py
```

Result: **193 passed**, 31 warnings, 209.87 seconds. Warnings concern factor preprocessing DataFrame fragmentation (30) and the explicit reference rolling-covariance backend (1).

