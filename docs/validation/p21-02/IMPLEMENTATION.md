# Research interface and economic contracts

Install `factorlab[research-skfolio]` in a research environment. The optional upstream methods are lazy-loaded; ordinary portfolio and production imports do not require skfolio. The validated environment uses Python 3.14, skfolio 1.15.10 and project-compatible scientific dependencies. No Talyx runtime or its constraint-relaxing fallback is imported.

## Python entry

```python
from factorlab.research.cross_strategy.study import AllocationProtocol, replay_allocations

protocol = AllocationProtocol(
    methods=("equal", "minimum_variance", "risk_parity", "hrp", "cvar"),
    lookback=126,
    rebalance_every=21,
    investment=0.95,
    transfer_cost_bps=5,
    qualification="HISTORICAL_REUSE_MODELED_AVAILABILITY",
)
result = replay_allocations(net_returns, available_at, protocol)
```

`net_returns` is an ordered timestamp-by-strategy DataFrame, with timestamps identifying return-interval starts. `available_at` is an exactly aligned Series identifying when the complete interval return becomes available. Decisions use observations and releases strictly before the decision timestamp. Unknown returns produce DATA_LIMITED for the complete declared family, not a smaller surviving portfolio. All strategies in this low-level replay must already share currency, calendar, return period and economics; use the account contracts or public input binder to qualify those definitions first.

`risk_budgeting` accepts a tuple of positive shares matching DataFrame column order and summing to one. `risk_parity` uses equal risk shares. A capital fraction is not an underlying asset-exposure cap: a strategy may have signed or leveraged actual positions.

`PortfolioOptimizer(OptimizerConfig(objective=...)).optimize(OptimizationInput(...))` remains the optimization entry. New objectives require historical returns. Upstream RiskBudgeting/CVaR receive compiled bounds, linear exposure mandates and turnover constraints; HRP rejects linear/turnover mandates it does not implement. Shrinkage and tracking-error mandates are not silently passed through unsupported backends. The same original final validator checks every returned candidate.

## Account evidence

`contracts.py` separates:

- `AccountEquity`: one real equity ledger per capital pool, currency, external flows, availability and optional costs.
- `StrategyInput`: identity/version, returns, actual account affiliation, optional actual snapshots, fills, attribution and actual employed capital; target weights remain a separate field.
- `align_returns` / `strict_history`: all declared labels, observed missingness and release timestamps retained.
- `independent_account_returns`: flow-adjusted independent account returns only.
- `attributed_capital_returns` / `reconcile_shared_account`: attributed net P&L over actual capital, reconciliation against unique shared account equity and explicit unallocated economics.

The equity-return convention assumes external flows at closing valuation after interval P&L. Intraperiod flow timing must not be silently treated as a closing flow. Account costs already embedded in equity or attributed net P&L are not subtracted again.

Actual position snapshots require timestamp, asset, quantity, historical price, multiplier, currency and available_at. A snapshot is a complete strategy book, not a target table. Missing actual snapshots are unavailable exposure evidence; empty exposure must not be inferred from absent records. Caller-supplied sector/market metadata and economic factor sensitivities require their own as-of timestamps.

`diagnose_returns` returns covariance/risk operators, rolling correlations/covariances, Euler contributions, empirical tails/co-loss, drawdown and concentration. `aggregate_exposures` aggregates executed signed asset values and absolute gross positions before netting. Statistical PCA loadings are not economic style identities. Nonfinite/undefined scientific statistics remain unavailable values with status rather than zeros.

## Existing Research Runner

`cross_strategy` is CPU-only, takes empty task parameters and exactly two named JSON inputs: `definition` and `data`. Definition fields are `schema_version: 1`, `qualification`, `timestamp_semantics: "INTERVAL_START"` and `protocol`. Data fields are `schema_version: 1`, `strategies` and `observations`. Strategy metadata records strategy_id, version, account_id, currency, calendar, return_period and evidence_status. Observation keys are timestamp, available_at and every exact `strategy_id@version` label. Explicit nulls preserve missing returns.

```bash
python -I tools/research/prepare_cross_strategy_smoke.py --output NEW_INPUT --commit FULL_COMMIT
factorlab-research validate --manifest NEW_INPUT/manifest.json
factorlab-research plan --manifest NEW_INPUT/manifest.json
factorlab-research dispatch --manifest NEW_INPUT/manifest.json --output NEW_OUTPUT
```

The fixture is CONDITIONAL_SYNTHETIC and is not historical financial evidence. Public tasks write definition.json and study.json and reuse worker reports, environment receipts and ExperimentTracker. A successful task may still contain scientific DATA_LIMITED/failed method outcomes; task execution success does not erase financial qualification.

## Joint stress boundary

`transform_returns` preserves row synchronization and reports FIXED_RETURN_STRESS. Common-factor correlation mixing preserves each marginal sample mean/volatility; volatility stress, common loss and concentrated strategy loss have explicit magnitudes. Funding reversal needs the actual aligned funding return contribution; asset-loss attribution needs aligned asset P&L components. Liquidity execution requires an existing native account/order replay. Unsupported economic mechanisms stay UNSUPPORTED.

`joint_bootstrap` reuses the existing stationary index generator once per path for the entire strategy matrix. Frozen allocation schedules stressed on transformed returns are distinct from re-estimated allocations, recomputed strategy signals or actual shared-account execution.
