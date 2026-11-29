# Private signal integration validation

## Source-level signal reproduction

The supplied research validator was run against lightweight private source copies,
using the original frozen market data and archived account inputs. The three
trend implementations use the existing offline-trained causal monthly Ridge
artifact mechanism for inference; independent branches omit an unused legacy
object. No strategy parameters, indicators, target algorithms or order filters
were changed.

All five versions completed 105 early-window, 209 development-window and 157
recent-window target comparisons each: **2,355 target records** in total.
Maximum absolute target-weight error was **8.881784197001252e-16**; the two
independent branches had zero target error. Ordered ticker/direction records,
order counts and amounts passed the supplied validator's original tolerances
(`rtol=1e-9`, `atol=1e-7`). These are source-level comparisons against the
research ledgers, not yet the completed installed-package acceptance result.

The unchanged original validators have separately completed all five versions:
2,355 records, with 105/209/157 records per version across the three windows.
Maximum absolute weight error against the archived targets was
8.881784197001252e-16; ordered original orders passed their original tolerances.
These independent original baselines are separate from lightweight-source and
installed-package comparisons.

## Generic public interface

The targeted public test run completed **47 tests** covering source-allowlisted
packages, file-relative JSON resources and license retention, V2 protocol
compatibility, synthetic signal order/adjustment conversion, and installed-package
fresh-worker isolation with identically named private modules.

After merging the financing implementation, the targeted generic interface,
signed execution, signed admission and runtime admission regression run completed
**151 tests in 39.37 seconds**, all passing.

The eight-instance synthetic execution-contract suite and expanded signal-state
suite completed **20 tests in 36.93 seconds**, all passing. These cover shared
same-direction ownership and independent NAV, aggregate capital limits,
opposite-direction rejection, borrowing/buying-power/maintenance rejection,
financing-cost attribution, partial-fill residual cancellation and restart/lost-ack
idempotency. Synthetic instances do not establish eight real strategy packages'
combined signal behavior.

The instance-runtime suite completed **17 tests in 43.19 seconds**, all passing,
including official account maintenance-margin deficiency propagation, equality at
the maintenance boundary, and rejection of missing required margin facts.

## Installed-package execution samples

Each installed package generated a decision from a fresh USD 1,000 allocation
with no holdings. These actual quantity deltas were submitted through the merged
Alpaca decision adapter and portfolio executor under shared same-direction funding.
The offline broker used sample prices for both execution quotes and position marks.
Both independent versions filled their submitted orders, retaining quantity-step
residuals. All three trend versions filled their admissible long orders but remained
blocked on fractional short orders (`FRACTIONAL_SHORT_UNSUPPORTED`). These broker
constraints were retained without rounding away or rewriting the original signals.
This is a five-package execution sample, not a complete portfolio acceptance run.

## Archived target-direction conflicts

Across all ten pairs of the five private versions, aligned archived target records
contained zero opposite-sign symbol/session conflicts in each of the three windows
(105, 209 and 157 aligned decision dates). This comparison does not model residual
positions after partial fills and does not include the existing deployed strategies;
those execution-state combinations remain part of portfolio integration testing.
No signals were netted or rewritten for this measurement.

## Pending acceptance work

- TODO: finish and record all installed ZIP replays.
The 252-session input window was compared with the complete prefix on all 2,355
archived decisions, using frozen-model inference for the trend versions. Maximum
absolute target error was 2.609024107869118e-15. Returned state matched exactly;
ordered ticker/direction pairs and order amounts passed the unchanged research
order tolerances. This validates the bounded market-input window on these replay
cases; frozen model production still uses its original longer training history.
All five installed private packages passed boundary samples at USD 20, 1,000 and
10,000 with empty initial holdings. Initial checkpoint peak matched actual capital;
a repeated same-week invocation returned null target weights and no orders;
margin-call input overrode that gate; a newly loaded package with the persisted
checkpoint returned exactly the same forced decision and state. These 15
version/capital combinations exercise actual private signals, without asserting
linear order scaling across participation limits or covering every daily session.
- TODO: finish Linux execution-lock compatibility and constrained resource measurements.
The branch has merged the official financing integration from origin/main
(40143a9). Earlier installed-package replays stopped when the runtime identity
changed during development; completed windows are diagnostic evidence only. A
fresh complete replay uses an immutable copy of the merged runtime under Linux
with CPUQuota=200% and MemoryMax=1G.

- TODO: finish common execution, eight-instance portfolio ownership,
  reverse-direction conflicts and recovery validation on the merged runtime.
Daily Alpaca read-only references now support `yahoo_ratio` through the existing
production history preparation path, with exact historical-feed qualification,
raw/adjusted provenance and causal complete-session checks. The combined production data, instance-runtime, signal-runtime and package suites
passed **51 tests in 38.33 seconds** on the integration branch, including real
`StrategyData.event` / `MarketDataService` / `MarketCache` integration with a
synthetic history client. Wrong feeds, adjusted intraday requests, incomplete bars
and future arrivals are rejected. The independent benchmark provider and exact
total-return series identity are retained.
- TODO: bind private release configurations to the deployment's authorized
  historical feed and original total-return benchmark source. The replay-only
  reference-source identifier is not a production feed configuration.
Outstanding simulated financing obligations now enter the declared allocation
`nav_adjustment`, using the existing economic-charge journal at the broker account
observation time. The signal adapter adds this signed amount to research NAV,
without changing spendable cash. The focused settlement integration test passed:
a simulated obligation reduces research NAV only, its matching broker settlement
replaces it with an actual cash debit, and future obligations are excluded.
The accompanying signal-runtime/package tests passed, including nonzero NAV
adjustments with unchanged raw-order conversion. This declaration change requires
rebuilt private release manifests; the ongoing historical replay remains tied to
its earlier immutable runtime and releases.

Private source, exact configuration, model artifacts, frozen data, original ledgers
and finished strategy archives remain outside this public repository. Historical
reproduction does not remove retrospective universe selection or fixed adjusted-data
vintage bias, and does not authorize account risk or production promotion.
