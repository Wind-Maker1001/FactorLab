# Factor and sequence contracts

## AUD-A-006

Beta uses the centered rolling covariance kernel for both covariance and market self-covariance. Both require a complete finite window; a missing asset observation invalidates only that asset's numerator, and zero market variance produces missing beta. Pandas index alignment is retained. Monthly Ridge feature beta keeps its [-1, 4] clipping; label beta remains unclipped, and no residual lag is changed.

Regression evidence includes legal simple returns at ordinary and near-constant scales, positive/negative self beta, a 20% return spike entering and leaving the window, asset-local missingness, zero market variance, and the complete six-feature Ridge panel against 100-digit Decimal window calculations. Existing rolling operators with different financial purposes are unchanged.

## AUD-A-013

Sequence sampling applies the selection's mature-training-only directions after reading history. The direction vector follows `FeatureRequirement.ordered_columns`, not selection ordering. A new InputBatch contains the transformed values and retains mask, keys, history dates and role. Fold execution copies hold separate direction maps; source history is never signed in place.

Tests cover train, validation and test roles, reordered feature axes, opposite fold directions, repeated use of the first fold, missing masks, and both DataFrame and partition-read history sources. Future observations lie outside the sampled history.

## AUD-A-018

Equal factor values share one quantile. Average ordinal rank positions are assigned against the original qcut ordinal boundaries; untied assignments therefore retain the previous boundary policy. Constants occupy a central bucket, leaving both extremes empty. Empty buckets and fewer populated buckets than requested are valid. Spread is missing whenever either extreme has no realized mean. Factor selection counts and label coverage remain separate, and labels never influence bucket membership. Both numeric workspace and table paths share this assignment contract without changing caller row order.

Frozen reference code, stored Golden tables, hashes and traces are preserved. The initial unadjusted Golden run failed on its old constant/tie arbitrary-bucket expectations. The differential tests now use an independent equal-value block midpoint oracle only for tied quantile rows, while comparing all other tables, untied quantile rows, turnover membership and average ranks to the original Golden. IC summary is not derived from quantile spread and remains compared unchanged.

## Executed regression evidence

Python 3.14 research runtime; commands run from the repository root:

- `python -m pytest tests/research/test_factor_metrics_report_phase1.py -q`: **12 passed**, 4.89s. Three pre-existing empty-correlation mean warnings occurred for the added constant input.
- `python -m pytest tests/research/test_model_history_sampling.py tests/research/test_stable_covariance.py -q`: **50 passed**, 11.69s. Native covariance was unavailable; the centered reference kernel ran with its explicit O(N*M*W) warning.
- After adding the complete Ridge-panel test and updating differential assertions, `python -m pytest tests/research/test_factor_metrics_golden.py tests/research/test_walk_forward_factor_selection.py tests/research/test_stable_covariance.py::test_ridge_complete_feature_path_legal_near_constant_spike -q --tb=short`: **359 passed**, 56.60s. The 76 warnings comprise empty-correlation means, the existing categorical-groupby deprecation, and the explicit reference-kernel warning.

## Bounded historical candidate screening

Screened the checked-in `results/p14-04-alpha-discovery/accounts` and `results/p15-r01-funding-carry` JSON/CSV/Markdown receipts for qlib monthly Ridge, sequence/selector identities, and quantile outputs. The account subtree had no matching receipts. Funding-carry's `mechanisms-v1/protocol.json` explicitly declares `AVERAGE_PERCENTILE_RANK_CEILING_TIMES_5; TIES_NEVER_SPLIT` and identifies its separate cross-sectional statistics implementation; it is not an output of the changed factor evaluator and is excluded from A018 recomputation. Its quantile beta/liquidity fields alone do not establish use of the changed beta operator.

No matching A006 actual beta input receipt, A013 sequence + selector + negative-direction fold receipt, or A018 changed-evaluator constant/tie quantile receipt was identified in this bounded candidate set. Historical numerical impact remains **BLOCKED** for those identities until the corresponding original inputs, model/fold selection receipts or evaluator provenance are available. No historical return estimate or ranking correction is inferred from synthetic regressions. Prior R01 review was not rerun.
