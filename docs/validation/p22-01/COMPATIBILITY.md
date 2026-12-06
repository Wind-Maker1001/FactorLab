# Financial and decision compatibility

The generic entry has two daily cash adapters: existing US cash equities and China A-share cash equities. Both execute daily whole-share target portfolios at the next opening session. China retains board lots and T+1 share sellability; US retains settlement-locked proceeds. The package may use any explicitly covered eligible trading identities, not the original eight-symbol list. Reference instruments are read-only. Current input instrument IDs equal the package trading symbols.

## Representative strategies

| Strategy | Evidence | Financial disposition |
| --- | --- | --- |
| DualMA | Thin V2 example calls existing crossover calculations. Generic worker decisions match direct calls; next-open quantities, cash and NAV match an independent integer-share ledger, including empty-target HOLD days. | Full daily cash-equity replay. This adapter is not the leveraged USDM DualMA contract. |
| V179 / V182 | Actual factory-built packages match native weekly plans and quantity deltas, with adjusted holdings and checkpoint continuation. | Explicitly refused: native quantity-delta LIMIT DAY fractional execution is not whole-share MARKET target execution. |
| Funding Carry | Existing runtime packaged using its factory's sibling-module pattern. Worker/direct decisions and restored state match across observation and funding settlement events. Undeclared forecasts are excluded from worker events. | Explicitly refused: perpetual funding, derivative exposure and settlement are not daily cash-equity accounting. |
| Adaptive grid (two variants) | Existing decision implementations match isolated worker calls and restored JSON state. | Explicitly refused: persistent limit-order lifecycle and derivative inventory are not daily cash-equity targets. |

## Additional native account path

`strategy_package_funding.py` additionally connects V2 signed target packages to existing `PaperStrategyExecution`, `PaperBroker`, `TradingController` and `PaperStore`. Its explicit contract is unlevered USD-M collateral with fractional quantity steps, MARKET/GTC orders and injected-quote full fills. The external NEWUSDT fixture exercises long entry, long close/short entry, short close, trading fees, mark-to-market PNL, simulated funding, persisted bar quotes across `book_funding`, account isolation, `output_level` (`summary`/`standard`/`full`) retention parity, and recovery both before initial checkpoint publication and after committed steps (`committed_count >= 1`, exercising `controller.reconcile()`). Daily evaluation groups actual account valuations using 365-day annualization by default rather than treating intraday events as daily returns.

This additional path does **not** change the dispositions in the table into unrestricted support for the named strategies. Funding Carry's closed-bar/confirmed-settlement runtime still does not declare a prospective funding forecast stream; its native participation/delay research economics are not numerically equivalent to injected-quote full fills. Installed-wheel Runner acceptance (`validate --json`, `plan --json`, `local`, `unpack`, Tracker `results`) and bounded independent review of this bounded path are completed at commit `61672a47` (see `INSTALLED_ACCEPTANCE.json` and `REVIEW.md`).

For V179/V182, a fractional buy LIMIT below an untouched session low must remain unfilled; conversion to next-open MARKET would incorrectly create inventory and fees. The existing native weekly plan/equivalence engine does not supply a daily LIMIT DAY matcher. This is the minimal financial blocker, not a rounding problem.

For grid, existing `research/grid_simulation/paper.py` preserves pending orders and next-tick cancellation/partial-fill races via its native execution harness. A generic target snapshot cannot encode which resting order filled before cancellation. Reusing that harness would require an order-event bridge with the same pending timeline; the cash/target adapter intentionally does not approximate it or rewrite the grid strategy.

These are different evidence classes. Worker numerical parity is not evidence of financial replay parity for a refused market or decision kind. The previous specialized `strategy_replay` remains the research path for its existing native contract.

`tests/research/test_strategy_package_compatibility.py` records these cases. `test_strategy_package_replay.py` exercises both market ledgers, causal references, bounded history, warmup, fees, settlement, recovery and explicit partial-target refusal. A nonempty partial target map cannot be passed to an engine that would liquidate omitted positions; empty targets preserve HOLD semantics.

## External package

`examples/strategy_package_research/strategy.py` is an unregistered external implementation. It trades IBM/ORCL or the separate synthetic A-share pair and requests a bounded, read-only regime feature. Constructor configuration, including lookback and requested capital, is packaged through the existing V2 identity. The research window, fees and retained output level are data inputs. Changing the strategy's requested capital requires rebuilding the package configuration consistently with the account budget.

The supplied fixture is synthetic throughout, including its weekday-only calendar. It demonstrates onboarding and causal/account compatibility, not historical investment performance or production-market admission.
