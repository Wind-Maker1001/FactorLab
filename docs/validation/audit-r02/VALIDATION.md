# AUDIT-R02 execution and recovery

Baseline: `88437634662f21ccfebf0d79b81be7694afd3162`.

Validation uses offline exchange fixtures and local SQLite databases, without trading credentials or production infrastructure.

## Finding coverage

| Finding | Recovery contract | Regression evidence |
| --- | --- | --- |
| AUD-B-001 | Only the first authoritative observation establishes the exchange clock; UNKNOWN does not establish it. Later observations retain strict ordering. | `test_order_observation_admission.py`: submitted/immediate-fill clock skew, UNKNOWN first, duplicates and older confirmed events. |
| AUD-B-002 | Recovery events retain exact cumulative notional. Synthetic acceptance has zero quantity/notional and no execution activities. Legacy journals retain explicitly marked compatibility reconstruction. | `test_binance_demo_execution.py`: non-divisible Decimal amounts, repeated recovery, synthesized acceptance and cumulative decreases. |
| AUD-B-003 | Uncached historical events use the runner's actual Alpaca HTTP client. | `test_alpaca_signal_action_units.py`: event/replay fixtures with no HTTP attribute on the shared executor adapter. |
| AUD-B-004 | Switch reduction authorization binds persisted switch, signed decision and shared plan, and requires remaining owned close capacity. | `test_demo_instance_owner.py`: legacy per-order metadata rejected, plan binding accepted, insufficient inventory and changed switch rejected. |
| AUD-B-005 | Authoritative absence, transport timeout/failure and identity/accounting conflict remain distinct. | `test_demo_portfolio_adapter.py`: translated absence/transport contracts and retained conflicts. |
| AUD-B-006 | At most three DELETE attempts per original identity; every retry requires a newer authoritative active-order GET and a prior unknown cancellation outcome. | `test_binance_demo_runtime.py`: bounded retry predicate, durable retry history and shared bridge eligibility. |
| AUD-B-007 | Concurrent requests keep status, response weights, signing and transport timing request-local. | `test_demo_observability.py`: interleaved concurrent success/failure observations. |
| AUD-B-008 | Signed one-way close capacity is bounded by ownership and reduced by pending closes, for LIMIT and MARKET. Existing plan margin limits are not increased implicitly. | Binance execution and shared risk suites: signed closes, over-close rejection and cumulative close capacity. |
| AUD-B-010 | Local admission failure is recoverable and not a venue rejection. Explicit 429 permits same-ID retry only after cooldown and authoritative absence, with at most three POST attempts across restart; fresh reservation price commits before retry. Unknown outcomes do not permit repost. | `test_alpaca_execution.py`: local admission, 429 cooldown/retry, unknown retry, authentication rejection and strict reduction. |
| AUD-B-011 | Missing official equity/maintenance facts produce existing UNKNOWN or incomplete-risk outcomes. | `test_equity_margin_risk.py`, `test_shared_capital_snapshot.py`: missing facts and cumulative pending reductions. |
| AUD-B-013 | Only nonzero entitlement owners participate; missing split terms block rather than crash. | Corporate-activity suites: zero historical owner, missing terms, mixed ownership, partial posting and chronology. |
| AUD-B-015 | Zero-fill terminal exit reservations release at the common successful session recovery boundary; unknown and partially filled exits retain their capacity. | Runtime/session recovery regressions, including repeated recovery. |
| AUD-F-010 | Pause and clear failures are recorded independently as sanitized recovery obligations without replacing the original strategy cause. | `test_demo_release_activation.py`: both control failures, original cause and persisted summary. |
| AUD-E-006 | Quote cursors coalesce at one-second event boundaries. Nonquote events persist immediately. | `test_alpaca_cloud_runtime.py`: 1/2,000 quote fixtures, fewer than ten commits, no quote history, restart cursor precedes uncommitted quotes. |
| AUD-H-007 | Transaction/shutdown cleanup preserves primary errors. Worker failures reach the supervisor. SQLite BUSY exits 75; permanent errors exit 78. | Real SQLite BEGIN/COMMIT contention, rollback and reopen; extended-code classification; worker propagation and shutdown closure tests. |

## Transaction semantics

Quote cursor loss is recoverable from the last committed cursor through REST gap repair. Quote batching holds no transaction open between events. Bars and their cursor remain in the same commit; order intents, fills and unknown outcomes are not batched by the market worker.

SQLite extended error codes are classified by primary code. Shutdown attempts all resource closures while retaining the original failure. A failed admission commit precedes and prevents an exchange POST. Existing systemd restart policy handles exit 75; its permanent-error stop policy remains unchanged.

A durable strategy event uses the same decoded payload shape before and after persistence, including execution-activity collections.

## Executed offline checks

- Combined Alpaca admission/corporate-action and Binance reduction/risk suites: **272 passed**.
- Shared executor, observation, SQLite and cloud-runtime suites: **129 passed, 6 skipped**. Skips are existing Linux datagram-diagnostic cases on Windows.
- Quote cursor loss/restart REST-refetch regression: **2 passed** (1 and 2,000 quote cases).
- Broad shared trading run, excluding research-model fixtures: **755 passed, 6 skipped, 1 failed**. `test_paper_control.py::test_partial_fill_cancel_and_late_full_fill[CHINA_ASHARE]` expected `9799.8` cash but observed `9999.8000`. The same failure reproduced with unchanged baseline trading sources (four other market variants passed).
- TODO: reconcile the pre-existing CHINA_ASHARE late-fill cash expectation with that market's accounting semantics in its own remediation scope.
- Independent review identified cross-owner close-capacity subtraction, plan/account margin-scope coupling and stale market retry reservations. All three were fixed and the fix deltas independently reviewed; no remaining findings were reported. Unnecessary checks on already accepted local journal invariants were removed.
- Final integrated R02 matrix: **539 passed, 6 skipped in 124.17 seconds**. All skips are the existing Linux datagram-diagnostic cases on Windows. The separate strengthened cursor-loss/restart test also passed both cases.

The Windows test interpreter required timezone data, pandas, websockets, pyarrow, PyYAML and SciPy for existing fixtures. Earlier dependency/collection failures are not counted as passing tests.

The final targeted matrix is reproducible with `PYTHONPATH=src python -m pytest -q` and these files:

```text
tests/integrations/test_alpaca_execution.py
tests/integrations/test_alpaca_corporate_activities.py
tests/integrations/test_alpaca_portfolio.py
tests/integrations/test_alpaca_signal_action_units.py
tests/integrations/test_alpaca_cloud_runtime.py
tests/integrations/test_demo_portfolio_adapter.py
tests/integrations/test_demo_observability.py
tests/integrations/test_binance_demo_runtime.py
tests/integrations/test_binance_demo_execution.py
tests/integrations/test_binance_demo_network.py
tests/integrations/test_demo_instance_execution.py
tests/integrations/test_demo_instance_owner.py
tests/integrations/test_demo_instance_host.py
tests/integrations/test_demo_release_activation.py
tests/integrations/test_protocol_http200_cancel_recovery.py
tests/integrations/test_protocol_cancel_outbox.py
tests/integrations/test_demo_get_recovery.py
tests/integrations/test_demo_get_recovery_window.py
tests/trading/test_equity_margin_risk.py
tests/trading/test_shared_capital_snapshot.py
tests/trading/test_order_observation_admission.py
tests/trading/test_sqlite_diagnostics.py
tests/trading/test_portfolio_execution.py
```
