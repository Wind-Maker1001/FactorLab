# Research-to-execution integration

Baseline: `345dde2014e595e13bfc0ad2071e3e61253c1846`.

## Final P15 integration

Integrated `origin/main` at `d725a402` after P15-01,
P15-02 and P15-03 merged. Shared factor registration and portfolio construction
remain the financial implementations; Funding Carry adds incremental portfolio
continuation and reuses the shared settlement-window primitive. The original
cloud offline acceptance combination passed all 306 tests on both Windows
Python 3.13.9 (53,069.11 seconds) and 3.14.0 (53,079.42 seconds).
The integrated historical/runtime differential passed
for 2025-06-01–2025-09-01 with warm-up from 2025-04-02: 152 eligibility and
152 score comparisons, identical emission dates and final continuation, zero
maximum target-weight difference, and 1,880 explicit zero targets. All 30 frozen
research assets remain inputs; execution qualification retains its 27 assets.
Peak state is 1,440 bars and 23 funding records per asset. The first merged
Python 3.13.9 finance/runtime/package batch passed 88 tests in 128.16 seconds.
The retained-target validator initially failed before computation because its
old CLI-module entry no longer exports `make_targets` after P15-01. It now loads
the extracted alpha workflow when present, while retaining support for the
explicit pre-extraction baseline source tree. All ten retained target paths
reconstructed exactly, including Funding Carry, the three mechanisms, matched
controls and dynamic benchmarks.
The integrated Python 3.14.0 P15 finance/workflow/V2/Paper/S03 batch passed
504 tests in 179.54 seconds, with three empty-input numerical warnings in the
risk primitive tests. Follow-up portfolio/source-inventory checks passed 48 tests
on Python 3.13.9 and 53 on Python 3.14.0. The first expanded Python 3.13.9
batch had 508 passes and one package source-identity failure: portfolio source
was edited between package construction and Worker loading. The stable-source rerun passed 510 tests in 184.59 seconds with the same three
empty-input numerical warnings; the failed run is not acceptance evidence.
The S03 failure
diagnostics from `a3d1951c` remain in place; the original intermittent CI failure
has not yet been attributed to a confirmed runtime defect.

The supported research adapter is the frozen P14-04
`negative_funding_sum_168` control. Its financial parameters and historical
qualification remain unchanged. The independent financial study and forward
observation are tracked in [PR #302](https://github.com/Wind-Maker1001/FactorLab/pull/302);
its financial series is separate from the local full-fill software experiment.
The public build command and dependency
requirements are documented in [the research workflow](../../RESEARCH_WORKFLOW.md#frozen-research-to-a-v2-strategy-package).

## Execution evidence boundaries

The local V2 Paper adapter exercises signed targets, durable receipts, explicit
zero targets, confirmed funding accounting and restart recovery. Its model is
`injected_quote_full_fill`, not the historical engine's adverse slippage,
participation, reserve and terminal-liquidation model. These are separate
execution comparisons, not a reproduced financial return.

The official adapter capability and host checks below prevent an experimental
Funding Carry order run at this baseline. The strategy remains signed; neither
negative weights nor the existing capability guards are removed.

## Official host observations

Read-only checks on 2026-11-30, using the existing owners and state roots:

| Owner | Observed state | Effect on this experiment |
|---|---|---|
| Binance Demo | `factorlab-demo-execute.service`: failed, exit status 78; health `EXITED`, `ready=false`, `dispatch_eligible=false`; last reconciled 2026-11-27T19:54:40Z | No new experimental dispatch through this owner |
| Binance campaign | Expired 2026-11-27T19:57:11Z; scope NVDAUSDT, 0.04 quantity, 7 USDT, one open order | Does not authorize the frozen 30-asset, 10,000-USDT Carry configuration |
| Binance V2 capability | `DemoInstanceExecutionAdapter.qualify` rejects shorting with the cash-funded PortfolioExecutor; its order capability is LIMIT/GTC, while Carry declares MARKET/GTC | Carry cannot become executable by adding a package alone |
| Binance input payload | `ClosedBar` and `read_closed_bars` retain OHLC and base volume, but omit exchange kline quote volume | Carry requires actual quote notional for frozen liquidity eligibility; `close * volume` is not a substitute. TODO: preserve exchange quote volume through the shared feed/event contract before official Carry activation |
| Alpaca Paper | `healthy=false`, `account_recovered=false`, `InterruptedError`, stopped trade stream; heartbeat 2026-11-27T19:56:39Z; existing strategy `v69-original` waiting for next week | Existing V69 owner is not currently ready for an independent official execution validation |

The Binance cloud health command returned its JSON evidence; the separate
legacy deployment-status module was unavailable in that installed environment.
Alpaca health returned an unhealthy result. No service, account, journal or
strategy was stopped, reset or replaced. These observations do not reclassify
an expired campaign as an exhausted global budget: the health snapshot reported
remaining global budget, but the campaign and owner readiness were still
insufficient.

## Local validation and package artifact

A real package was built and installed from the original frozen contract,
original configuration bytes, completed account audit/summary, verified execution
qualification and passing historical differential. Its content identity is
`86f212cf261b5c28268b428e99d76f30afedef6872aa0177a3eb213e05c5da0f`.
The account binding is `p15-04-funding-carry-software`; it is package metadata,
not a newly authorized official account. Rebuilding with changed implementation
or evidence creates a different package identity. The installed real package
also loaded successfully through the isolated Worker using the current numeric
runtime.

The fixed-event research → package → installation → isolated Worker → durable
Paper execution → common-window comparison test passed with the full 30-symbol,
1440-hour causal warm-up. It verifies signed targets against the shared research
kernel, explicit zeros, restart recovery and duplicate receipt delivery. Its
focused package/Paper/comparison batch passed 29 tests in 446.83 seconds.

The subsequent focused runtime, provenance, Paper and comparison batch passed
33 tests in 28.23 seconds, including the full-state response budget and fixed
sizing NAV across execution phases. The CSV adapter additionally passed its
explicit account-export timestamp/fee-column tests.

The first real historical differential checked 152 daily eligibility and
funding-score observations with zero target-weight difference on common dates,
but failed emission-calendar equality (113 runtime emissions versus 84 batch
emissions). Continuation compared prior weights positionally rather than by
asset name when columns were noncanonical. The alignment is corrected and a
reverse-column regression added. This failed run is not acceptance evidence.

The corrected replay passed for 2025-06-01 through 2025-09-01, with causal
warm-up from 2025-04-02: 152 daily eligibility comparisons, 152 funding-score
comparisons, matching target-emission calendars, zero maximum absolute target
weight difference, matching final portfolio continuation, and 1,880 explicit
zero targets. State remained bounded at 1,440 bars and 23 funding records per
asset. The frozen research universe remained 30 assets; the verified execution
qualification selected 27, excluding FTMUSDT/WAVESUSDT for unresolved exit/funding
identity and EOSUSDT for absent execution-rule identity. Publication at bar close
and settlement effective time is a historical assumption, not network-receipt
evidence. The associated runtime/research regressions passed 11 tests in 24.36
seconds.
