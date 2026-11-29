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

The unchanged original validator has separately completed the first version's
471-record baseline, with maximum absolute weight error
8.049116928532385e-16. The other original baselines, bounded-history comparison,
and installed-package worker replays are running independently.

## Generic public interface

The targeted public test run completed **47 tests** covering source-allowlisted
packages, file-relative JSON resources and license retention, V2 protocol
compatibility, synthetic signal order/adjustment conversion, and installed-package
fresh-worker isolation with identically named private modules.

## Archived target-direction conflicts

Across all ten pairs of the five private versions, aligned archived target records
contained zero opposite-sign symbol/session conflicts in each of the three windows
(105, 209 and 157 aligned decision dates). This comparison does not model residual
positions after partial fills and does not include the existing deployed strategies;
those execution-state combinations remain part of portfolio integration testing.
No signals were netted or rewritten for this measurement.

## Pending acceptance work

- TODO: finish and record all unchanged original baselines and installed ZIP replays.
The 252-session input window was compared with the complete prefix on all 2,355
archived decisions, using frozen-model inference for the trend versions. Maximum
absolute target error was 2.609024107869118e-15. Returned state matched exactly;
ordered ticker/direction pairs and order amounts passed the unchanged research
order tolerances. This validates the bounded market-input window on these replay
cases; frozen model production still uses its original longer training history.
- TODO: complete daily/nondecision, margin-call, state restoration and capital-scale
  cases using private signals, beyond the public synthetic contract tests.
- TODO: finish Linux execution-lock compatibility and constrained resource measurements.
- TODO: after the financing integration dependency is merged, validate common execution,
  portfolio ownership, reverse-direction conflicts and recovery.

Private source, exact configuration, model artifacts, frozen data, original ledgers
and finished strategy archives remain outside this public repository. Historical
reproduction does not remove retrospective universe selection or fixed adjusted-data
vintage bias, and does not authorize account risk or production promotion.
