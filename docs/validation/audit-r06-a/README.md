# Execution dependency decoupling

Baseline: `d962206a7133f44d96b25ddf0861e1e3979b2ca7`.

`measure_architecture.py ROOT OUTPUT` records explicit resolved imports, excluding TYPE_CHECKING, separating function-body imports, and computes module and top-subpackage Tarjan SCCs. Parent package initialization is not synthesized into the static graph. `baseline.json` includes located edges, dynamic-loading calls, declared CLI scripts and deployment launch commands. Historical SCC totals are comparison data, not acceptance thresholds.

Baseline measurements precede extraction. Runtime cold closures and installed-wheel measurements are separate evidence from these static graphs. Explicit imports retain both the imported base module and resolved child module for `from package import child`; nontrivial SCC totals exclude singleton self-imports. Other audit tools that keep only the child may therefore report different edge totals. The baseline has 847 modules, 3,524 located edges, one top-import module SCC of size 2, and 16 all-import module SCCs (largest 77); top-subpackage SCC sizes are 23 / 26 for top / all imports.

Protected credential-file infrastructure now resides in `security/protected_files.py`, independently of Binance credential semantics. Alpaca reads those helpers directly; Binance retains its credential wrapper and compatibility method names. Descriptor-relative traversal, no-follow opens, ownership, private permissions, link counts and systemd credential ACL rules are unchanged. The existing ACL fixture now patches the extracted helper's OS boundary as well as the wrapper. Linux POSIX credential and Alpaca lifecycle coverage passed **42 tests** (Ubuntu WSL, Python 3.12 supplementary platform coverage); supported-interpreter regressions run on Python 3.14 Windows. The added Alpaca test rejects readable-by-others, symlink and hardlinked secrets.

## Observed dependency and cold-start changes

Twelve relevant unique dependency pairs were removed (complete list in `comparison.json`): execution/grid consumers no longer reach experiment implementations, portfolio consumption no longer loads acceptance tooling for receipt mapping, five common trading modules no longer import Alpaca models, and Alpaca credential loading no longer imports the Binance credential class.

The nontrivial module SCC count remains **16**, largest **77**; top-import SCC remains size **2**, and package aggregate SCCs remain **23 / 26**. The affected execution SCC decreases **7 → 5**; other package-level connectivity remains legitimate research or orchestration connectivity. This is dependency-direction improvement, not SCC elimination.

Three fresh Python 3.14 processes per case were measured from independently installed baseline/candidate wheels with identical dependency versions and one numerical thread. `baseline-imports.json`, `baseline-policy-imports.json` and `after-imports.json` retain complete loaded-module lists, durations and Windows process memory. `comparison.json` contains medians. Building either causal grid policy now loads **140 modules instead of 194**, with no experiment modules: funding median **0.166 → 0.103 s**, RSS **29.75 → 25.92 MiB**; volatility **0.186 → 0.100 s**, RSS **29.72 → 25.86 MiB**. Simple service-module imports already deferred those experiment imports, so their module counts are unchanged; measured startup differences there are small run-to-run variation, not claimed improvements. Policy construction exercises the deferred execution dependency rather than treating an idle module import as the entire production closure.

The existing Azure B2ats v2 target remains 2 vCPU / 1 GiB with a minimum one-minute strategy cycle. These Windows measurements compare affected installed paths; they do not change deployment capacity settings.

### Retained dependencies

- `trading.dual_market` intentionally composes synthetic accounts and `FakeTransport`; it is not imported by the measured production service entries.
- `trading.observations`, `realtime` and `realtime_service` explicitly orchestrate Binance observations, rules and streams. They remain venue-specific consumers, not broker-neutral account models.
- Strategy research/CLI modules still use ExperimentTracker/provenance for research handoff and reporting. They are distinct from the execution grid-policy and restore paths cut here.
- Original-dispatch reconciliation in PortfolioExecutor retains durable dispatch-domain checks and original client-ID validation; removing them would weaken recovery identity.
- Alpaca HTTP retains its authentication, redirect and unknown-write semantics. Shared public HTTP extraction is owned by PR #416; no duplicate HTTP implementation was introduced here.

## Equity maintenance boundary

`trading.contracts.EquityMaintenance` exposes only marked maintenance and worst-executable-price opening maintenance. The Alpaca adapter supplies unchanged broker formulas; the public executor, risk, capital and paper paths use this contract. Margin-enabled paper brokers require explicit injection, including the existing research replay wrapper. A non-Alpaca injected calculator test verifies actual maintenance changes; omitted injection fails at construction. Ordinary cash/futures accounts need no calculator.

Focused paper/risk/research replay coverage passed **62 tests**. The broad trading plus Alpaca portfolio/signed/account-risk suite produced **895 passed, 6 Linux-only diagnostic skips, 3 failed**. All three failures reproduce on unchanged baseline `d962206a` with the same interpreter: the signed-strategy fixture requests fractional shorting, the dividend fixture omits the required dividend announcement association, and the dispatch-loss case expects an `MSFT` reason absent from the result. These failures are not new margin-calculator regressions.

TODO: reconcile `test_qualified_mixed_decision_uses_official_asset_rules_and_recovers` with whole-share short qualification, and independently repair the dividend-announcement/daily-loss fixtures in `test_portfolio_account_risk_http.py`; preserve current safety refusals while determining the appropriate fixture/behavior correction. These pre-existing failures are outside dependency extraction, and are retained rather than weakening contracts to make the tests pass.

## Independent installation and review

The candidate wheel's execution fixtures ran outside the source tree using `python -I -m pytest ... -o pythonpath=`: **104 passed**, with one historical research-journal test unable to import optional `yaml` in the execution-only environment. That research fixture is covered by the full research-environment extraction suite; no production dependency was added to satisfy it. The installed execution selection covers paper maintenance, risk, FIFO and standalone strategy/session consumers. Source-tree continuous-window, recovery, instance-capability/expiry and synthetic dual-market regressions additionally passed **91 tests**.

Independent read-only reviews covered primitive/receipt extraction and protected credential files, then B-017 authorization/recovery wiring, then the narrow maintenance-provider propagation. No confirmed new correctness findings remained. Review checked broker policy ownership, nested exact execution decoding, descriptor ACL behavior, STOP epochs, cumulative budgets and provider persistence across account restore/transaction rollback.

### Reproduction

- `python -I docs/validation/audit-r06-a/measure_architecture.py ROOT OUTPUT`
- Build baseline `d962206a` and candidate wheels into separate Python 3.14 environments; use the identical dependency versions recorded in the import JSON files.
- `python -I docs/validation/audit-r06-a/measure_imports.py VENV_PYTHON OUTPUT` (three fresh processes per entry; policy cases call the real candidate policy constructors).
- Broad regression: `python -m pytest tests/trading tests/integrations/test_alpaca_signed_execution.py tests/integrations/test_alpaca_portfolio.py tests/integrations/test_portfolio_account_risk_http.py -q --tb=short`.
- Supported-interpreter focused maintenance: `python -m pytest tests/trading/test_paper_equity_margin.py tests/trading/test_equity_margin_risk.py tests/research/test_p17_capital_replay.py -q`.
- Linux protected files: `python -m pytest tests/integrations/test_demo_cloud_credentials.py tests/integrations/test_protected_credential_boundary.py tests/integrations/test_alpaca_cloud_runtime.py -q`.

## Authorized execution windows

Standalone `demo_strategy_supervisor` now selects windows after successful GET recovery through `open_session`'s existing runtime/session boundary. Expired-window startup uses the existing continuous authorization; capability refresh advances the existing receipt watermark after definite HTTP 400 rejection, including renewal within the same window. Deployment prefixes, consumed client IDs, cumulative POST/notional, loss limits, STOP/HALTED and stop-epoch fencing are preserved. The supervisor and original strategy-session suites passed **39 tests**, including startup expiry, rejection recovery, single outbound POST identity and authorization limits. Grid/release paths retain their existing rotation machinery.

### Continuous session journal capacity

`open_session(continuous=True)` now passes that flag to both protocol and controller `PaperStore` instances. Existing continuous-capacity markers, incremental persistence and snapshot migration remain owned by `PaperStore`; fresh noncontinuous journals retain the 1,000-order / 10,000-event limits, and ordinary reopening of a marked journal retains continuous capacity.

Targeted Python 3.14 validation covered 79 cases: 76 existing session, supervisor, continuous-window and incremental-storage cases passed; the three added capacity cases passed after correcting their initial assumptions about protocol metadata and restart reconciliation. The added cases exercise fresh continuous journals and migration from bounded journals, retain exact historical event payloads and order identities across restart, and persist another guarded authorized POST after 1,002 orders and over 10,000 events in each journal. Fresh noncontinuous journals still reject both lifetime-limit overflows. Restart assertions require successful GET recovery before comparing order state. Existing cumulative POST/notional/loss, STOP/HALTED and uncertain-write recovery cases pass unchanged. No storage implementation or authorization mechanism changed.

Independent review found no concrete defects in the propagation or final regression changes. Reproduce with `python -m pytest tests/integrations/test_binance_demo_strategy_session.py tests/integrations/test_demo_strategy_supervisor.py tests/integrations/test_demo_continuous_campaign.py tests/trading/test_incremental_paper_storage.py -q --tb=short`.

## Adaptive grid, FIFO and receipts

The unique causal policies, calculators and adaptive execution engines now reside in `strategies/grid_adaptive.py`; `trading/fifo.py` owns in-memory authoritative-fill attribution; Binance `receipts.py` owns persisted order/query/trade associations. Historical data loading, paired research runners and directory-based FIFO loading remain in their experiment modules, which re-export the extracted APIs. Deployment and checkpoint schemas, funding causality, Decimal calculations and receipt validation retain their existing semantics.

The focused extraction suite initially produced 79 passes and two isolated adaptive-grid failures. Both failures reproduce on the unchanged `d962206a` source: serialized exact execution activities reached `OrderEvent` as dictionaries rather than `OrderExecution` objects. The adaptive consumer now reconstructs those nested values without weakening the exact-activity contract. Adaptive V2, lifecycle and restore coverage then passed all 21 cases. Nine cold-import boundary cases reject experiment or acceptance-tool imports while loading runtime consumers. Receipt, authoritative funding-ledger and breakout/limit-exit regressions passed all 98 cases.
