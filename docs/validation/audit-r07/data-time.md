# Data and time contracts

## A019 — event identity repaired; economic aggregation deferred

Version imports and ResearchDataAdapter/DataHub preserve `(symbol, funding_time, rate_type)`. Old files without a type retain an explicit missing type; they are not relabelled Regular. Imports and direct research event inputs reject malformed, NaN and infinite rates using the existing Binance Decimal finite-number contract. No rate is filled with zero. Same-time distinct source types are accepted once each; duplicate identical event identities are rejected.

Research signals reject same-time multi-event aggregation rather than choose an arbitrary last row or assume addition. TODO remains at this boundary. `known_funding` and `settled_funding` retain strictly earlier settlement timing. Replay preserves each event's mark, source type and stable settlement identity. Special replay requires explicit `funding_economics='linear_scenario'`; default consumers cannot silently promote it to verified fees. Scenario receipts expose the economic mode and source types, and detailed snapshots identify each mark/rate/type. Missing legacy types remain compatible and distinct from Regular.

The local economic evidence is `docs/research/p7-r02-grid-empirical.md`: the source generation contains 274 Regular and one Special event, and the report explicitly states that Special historical applicability is unbound and that the combined linear attribution is a scenario, not verified account charges. `docs/research/grid-funding-execution-evidence.md` also reports an overlay containing 278 Regular and one Special; an overlay is not proof that events are independently chargeable. The vendor funding-history documentation URL was requested, but no usable Regular/Special economic definition was retrieved. Neither independence nor replacement is established. Consequently aggregation is deferred, not guessed.

The synthetic cash-flow counterexample holds 50 units, with simultaneous Regular rate .01 at mark 100 and Special rate -.02 at mark 200: the explicit per-event scenario is -50 + 200 = +150. Combining rates at a single mark would produce a different result. The test checks two stable identities and both marks, and default Special rejection.

## A020 — explicit reproducible membership cutoff

`build_dataset` and `run_research` accept aware `as_of`, validated with the existing cross-market `instant`. Default retrospective cutoff remains `2026-10-27T00:00:00Z`; point-in-time mode continues to use each session close. `run.json` records `membership_mode` and `membership_as_of` (null for per-session point-in-time mode). No implicit present-time snapshot is introduced. Tests cover cutoff-dependent late membership, repeat default replay and naive cutoff rejection. The existing full research integration test additionally checks the persisted point-in-time receipt.

## A036 — legacy sessions are wall-clock labels

The existing schema session normalizer is reused by labels, calendar, legacy dataset assembly, walk-forward dates and universe filters. Naive and homogeneous aware inputs retain their local calendar date. Mixed naive/aware and mixed timezone columns are rejected. Universe bars, status and listing dates now use the same normalizer instead of leaving aware keys unmatched to naive grid keys. V2 daily-key strictness is unchanged. An instant must first be mapped by its market calendar; UTC conversion is not a session interpretation.

Tests use Asia/Shanghai and America/New_York sessions and both mixed-input cases across the real helper boundaries. Pandas currently emits its mixed-offset FutureWarning before rejection; future pandas rejection preserves the same contract.

## A037 — phase attribution and synthetic volume

Every 1Min normalization calls existing `phase_at`; `allowed_phases` filters but does not select the trading-date algorithm. Daily vendor session labels remain unchanged. The default and filtered minute paths agree for Sunday-evening New York activity assigned to Monday's trading date.

The yahoo_ratio formula is retained: `raw_volume / (adjusted_close / raw_close)`. Its output is explicitly labelled `SYNTHETIC_PRICE_RATIO_NOT_SHARES`; raw volume and vendor adjusted volume remain separate. A cash-dividend-only fixture changes the price ratio to .9 without changing either 100-share source quantity; the synthetic quantity becomes 111.111..., not actual shares, split-adjusted shares or vendor volume. Existing service acquisition/availability behavior is retained.

## Bounded historical screening

Screened only receipt names `run.json`, `definition.json`, `frozen-contract.json`, `protocol.json`, `activation.json` in `results` and `docs/validation`, at maximum depth three. Eight receipts were examined (two results, six validation). Seven contained funding/retrospective keywords:

- `results/p15-r01-funding-carry/activation.json`
- `results/p15-r01-funding-carry/mechanisms-v1/protocol.json`
- `docs/validation/mc-05/run/definition.json`
- `docs/validation/mc-05-f02/run/definition.json`
- `docs/validation/p19-06/historical/protocol.json`
- `docs/validation/p19-08/evidence/protocol.json`
- `docs/validation/p7-r11/protocol.json`

The two MC definitions explicitly say `funding: NOT_SIMULATED`; their retrospective keyword concerns acquisition availability, not cross-market membership. P15-R01 names the funding-signal controls and observed funding/mark execution. Its activation pins data version `0a041eabe38c319bec10febea04ece72a3c658279df9840bb493a02a93b221ee`. Thus P15 is an actual A019 consumer candidate, not proof of a same-time multi-type trigger. The version-bound funding parquet rows/type fields and imported rate bytes are not supplied by its published receipt; simultaneous-type/invalid-rate incidence and corrected selection remain BLOCKED on those exact inputs.

R01 `historical-impact.json` is reused, not rerun: P14-04 already identifies absent original normalized bars/funding and adjacent terminal funding roots, including their hash-bound identities. Those missing bytes also prevent A019 source-event screening for that account family. Existing empirical grid reports establish Special-event candidates, but their source generation's original event rows and historical applicability contract are needed before corrected economic charges can be calculated.

No matching cross-market retrospective run or yahoo_ratio historical signal receipt was found among these eight bounded receipts. A020 needs an original cross-market run, intended later cutoff and historical membership/availability inputs; A036 needs original timezone-bearing session input columns; A037 needs original default-minute overnight rows or price-ratio-volume signal inputs. Without these identities, changed-result counts are unknown, not zero. No old result, Golden, model or account was overwritten or rerun.

## Validation

- Initial targeted run: 28 passed, eight tests failed because the new rejection tests incorrectly expected ValueError instead of the existing DataQualityError. Assertions corrected to the existing error contract.
- Funding version/Hub/panel, execution, session/calendar, minute and service group: 52 passed in 6.32 seconds, five mixed-offset pandas FutureWarnings.
- Collector, signals, minute incremental and explicit cutoff regression group: 60 passed in 85.09 seconds.
- Full cross-market four-model integration initially failed before LightGBM fitting because the isolated environment lacked `lightgbm` (`LightGBMDependencyError`; 1 failed, 13.23 seconds). After installing project-declared LightGBM 4.6.0 and XGBoost 2.1.4, `python -m pytest tests/cross_market/test_research.py::test_us_four_models_topk_execution_e2e -q` passed: **1 passed, 42.07 seconds**, including persisted `run.json` membership mode/cutoff assertions.
