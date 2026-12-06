# Financial and decision compatibility

The generic entry has two financial adapters: existing US cash equities and China A-share cash equities. Both execute daily whole-share target portfolios at the next opening session. China retains board lots and T+1 share sellability; US retains settlement-locked proceeds. The package may use any explicitly covered eligible trading identities, not the original eight-symbol list. Reference instruments are read-only. Current input instrument IDs equal the package trading symbols.

## Representative strategies

| Strategy | Evidence | Financial disposition |
| --- | --- | --- |
| DualMA | Thin V2 example calls existing crossover calculations. Generic worker decisions match direct calls; next-open quantities, cash and NAV match an independent integer-share ledger, including empty-target HOLD days. | Full daily cash-equity replay. This adapter is not the leveraged USDM DualMA contract. |
| V179 / V182 | Actual factory-built packages match native weekly plans and quantity deltas, with adjusted holdings and checkpoint continuation. | Explicitly refused: native quantity-delta LIMIT DAY fractional execution is not whole-share MARKET target execution. |
| Funding Carry | Existing runtime packaged using its factory's sibling-module pattern. Worker/direct decisions and restored state match across observation and funding settlement events. Undeclared forecasts are excluded from worker events. | Explicitly refused: perpetual funding, derivative exposure and settlement are not daily cash-equity accounting. |
| Adaptive grid (two variants) | Existing decision implementations match isolated worker calls and restored JSON state. | Explicitly refused: persistent limit-order lifecycle and derivative inventory are not daily cash-equity targets. |

These are different evidence classes. Worker numerical parity is not evidence of financial replay parity for a refused market or decision kind. The previous specialized `strategy_replay` remains the research path for its existing native contract.

`tests/research/test_strategy_package_compatibility.py` records these cases. `test_strategy_package_replay.py` exercises both market ledgers, causal references, bounded history, warmup, fees, settlement, recovery and explicit partial-target refusal. A nonempty partial target map cannot be passed to an engine that would liquidate omitted positions; empty targets preserve HOLD semantics.

## External package

`examples/strategy_package_research/strategy.py` is an unregistered external implementation. It trades IBM/ORCL or the separate synthetic A-share pair and requests a bounded, read-only regime feature. Constructor configuration, including lookback and requested capital, is packaged through the existing V2 identity. The research window, fees and retained output level are data inputs. Changing the strategy's requested capital requires rebuilding the package configuration consistently with the account budget.

The supplied fixture is synthetic throughout, including its weekday-only calendar. It demonstrates onboarding and causal/account compatibility, not historical investment performance or production-market admission.
