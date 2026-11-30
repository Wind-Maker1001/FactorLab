# Private signal integration validation

## Confirmed-defect regression closure

Validation is in progress against `aeebd518acf2ed5685d00b0295fb41620fddb112`.
The strategy-runtime reproductions expose the admitted 9,000-bar request exceeding
4,194,304 characters, nested private-package import failures, one-/two-share full
closes truncated at adjustment factor 0.23, and non-JSON timestamp state. The
initial regression run reports nine failures and eleven passes. The economic
regressions also reproduce both repeated-fill/cancel replay conflicts and the
400-dollar empty-plan case reporting NAV 394 instead of 397, P&L −6 instead of
−3 and TWR −1.5% instead of −0.75%. The first six defects are reproduced before fixes. The final seven-defect scope
also includes intraday preparation of adjusted daily reference history: historical
completeness must use the expected daily sequence's last close while causality
and arrival checks retain the actual intraday signal cutoff. Before correction,
its targeted regression reports four failures and eight passes: valid previous
sessions are rejected at ordinary, holiday/weekend and early-close boundaries,
including November 30 14:31 UTC following November 27 18:00 UTC. Missing and
not-yet-arrived controls continue to reject. All seven defects are reproduced;
the focused strategy-runtime and market-data regression now passes 48 tests on
Python 3.13. The stable broader selection passes 116 tests; three added
same-day post-close cases exercise a separate existing preparation restriction
rather than the intraday reference defect and are excluded from this correction.
The required prior-session early-close, ordinary intraday, weekend/holiday,
missing-history and arrival controls remain covered. Final focused verification
passes 81 tests in 39.98 seconds. Both correction groups are integrated; combined
runtime/worker/native selection passes 141 tests on Python 3.13 in 534.80
seconds, including package/protocol, adjusted reference preparation, unified
strategy/cloud, private execution and V69/V179/V182 compatibility. Selected original-history replay
passes all 15 sessions (one per version/window), covering 32 exact raw full
closes, unchanged original orders, canonical dates and persisted restart with
no-order decisions. Maximum target-weight error is 1.0547118733938987e-15.
Five private candidates rebuilt against correction commit
`7f98ec4c6513271ca5e947388bbf8c5a1bb4ba3c` pass all five installed execution
samples and all five retained-asset qualifications. Existing historical artifacts
and the 2,355-case evidence are retained.

The complete 39×252 request with benchmark, configuration and checkpoint measures
5,027,117 encoded bytes. Request transport is bounded at 8 MiB on both host and
worker, including the full serialized request; oversized requests reject before
pool acquisition. The 4-MiB response bound and 16,384-reference-history ceiling
remain unchanged, with an additional 20,000-observation aggregate declaration
budget including trading/reference histories and latest observations.

Independent review of `adf874c11e7317b538b643444d36e4372f8e6bd7` confirmed
one B2 compatibility regression: root-only setup removed nested sibling absolute
imports. Both the private root and nested module directory are now installed
before private initializers/imports; ordinary and namespace nested packages cover
both approved root and sibling helpers with fresh-worker isolation. The focused
runtime/package rerun passes 45 tests in 34.96 seconds. Independent review of correction HEAD
`c623f3dc9939db41be7f655ec60421260ba64412` is complete with no outstanding
findings; all five candidates rebuilt against it pass execution and qualification.
Trusted CI is blocked during dependency installation: unconstrained supplier
resolution selects an lxml source archive and Windows lacks libxml2 headers.
Supplier requirements now match the existing full lock's `lxml==6.1.3`, which
provides Python 3.13/3.14 Windows wheels. New-head CI must validate this dependency
correction; no tests or merge requirements are bypassed.

Private-source root setup precedes private initializers and nested imports.
Full-close restoration requires an explicit zero target and grouped adjusted
orders exactly opposing the supplied adjusted holding; ordinary reductions keep
step truncation. Dates normalize only after the existing session validation.
Daily-reference completeness uses the expected sequence's last close, while
causal and arrival filtering retains the actual signal cutoff.
The economic corrections are integrated: execution deltas are checked before
opening an economic boundary, and spot capital NAV uses wallet plus marked
holdings before applying liabilities once. Repeated confirmations retain their
status/cursor semantics; fee-only deltas remain economic changes. The initial
four-suite economic run passes 71 tests, with four expanded fee-only/zero-delta
cases also passing on Python 3.13. The integrated financing, capital, reserve,
transfer and settlement selection passes 108 tests on Python 3.13 in 210.66
seconds. The affected execution and V69/V179/V182 native-compatibility selection
passes 193 tests on Python 3.13 in 406.30 seconds. Strategy integration remains
in progress.

A scan of retained original records finds 1,909 exact opposing-held full-close
orders across the five versions; archived session columns are timestamps. The
private signal wrapper already emits ISO strings, so original date values should
remain unchanged. Retained 2,355-case signal-equivalence evidence remains
unchanged; targeted historical coverage follows conversion and date-state
semantics rather than repeating all isolated workers.

## Final acceptance work in progress

Five private deployment candidates were rebuilt against runtime commit
`b13145f0ffa66855c9191032770c2b025260a1da`; all five installed samples and all
five retained-asset qualifications passed. This targeted identity refresh does
not repeat the retained historical replay or confer live deployment authority.

Historical-boundary reconstruction now uses existing evidence: capital postings supply
actual applied amounts and economic observation times; timestamped corporate
transformations enter the existing reconstruction sequence. Official receipt cash
posting is being separated from the original obligation attribution time. These
changes pass the targeted economic scenarios: the initial extended financing
selection passed 42 tests in 52.10 seconds, including a partial close plus capital
transfer, shared-short splits, late official settlement and restart. Focused
review identified distinct same-time actions requiring separate mark conversions
and legacy same-time snapshot retry compatibility; both are repaired.
The expanded economic/native selection passed 96 tests and failed one runtime
identity check in 315.17 seconds while source changes overlapped execution.
With source held stable, that native isolation test and all eight-owner cases
passed together: 9 tests in 85.79 seconds, including full partition settlement,
allocation conservation and duplicate-receipt checks. The lifecycle selection
separately passed 12 tests in 21.47 seconds, including untimed corporate cash
remaining pending. Complete-diff independent review did not execute because its
isolated checkout could not access the target; it supplies no review verdict.

Actual Azure-host Yahoo provider acquisition passed at
2026-11-29 16:43:23.099016 UTC: 252 original `^SP500TR` records, covering
2025-11-26 through 2026-11-27, with independent source/provenance and the
November 27 18:00 UTC signal cutoff. This was a read-only provider call using the
existing host environment, not a strategy run or a production capacity test.

The unchanged monthly Ridge trainer selects months present in authorized input
sessions and uses the original forward-label maturity and training cutoff rules.
Retained inputs currently end November 27: they cannot generate a December
artifact by inventing a December first-session observation. The next update must
acquire the real December first signal-session input and all required matured
labels, run the existing trainer locally into a new frozen artifact directory,
then rebuild/qualify candidates without replacing the historical packages. No
cloud training, worker fitting or fabricated future row is permitted.

| Acceptance | Current result |
| --- | --- |
| ENGINEERING_ACCEPTED | Targeted economic/native regressions pass; complete-diff independent review remains blocked and latest-head CI must qualify. |
| SIGNAL_EQUIVALENCE_ACCEPTED | Accepted: retain the completed 2,355 installed-package historical cases, 252-session equivalence and 55 current-data cases. |
| PORTFOLIO_EXECUTION_ACCEPTED | Accepted for the documented independent same-date execution, partial-fill and restart scenarios; scope below remains unchanged. |
| CAPITAL_ACCOUNTING_ACCEPTED | Accepted for signed occupied transfers, partial fills, uncertainty/restart, unrelated-owner progress and unsettled-fee reserves; 33 targeted tests passed. |
| FINANCING_ATTRIBUTION_ACCEPTED | Accepted for evidenced capital-transfer and corporate boundaries, executed eight-owner funding/borrow, partial closes, partial/full partition settlement, late fees and restart. Missing effective-time/economic provenance stays pending. |
| DATA_CONFIGURATION_ACCEPTED | Historical preparation and five candidate eligibility checks passed: 39×252 SIP inputs per candidate and independent 252-record Yahoo benchmark; actual Azure-host Yahoo acquisition also passed. Current execution quotes remain a deployment condition. |
| RESOURCE_ACCEPTED | Accepted for the local bounded sequential candidate and memory-pressure surrogate; actual production coexistence remains a deployment check, not an automatic merge gate. |
| MERGE_READY | Pending latest integration-head CI/trusted gate and review closure; Codex's previous request failed on account review quota, not a completed finding review. |
| DEPLOYMENT_READY | Not ready: contemporaneous execution quotes, live account authorization, frozen-model coverage at deployment time and actual production coexistence remain required. |

A read-only production snapshot at 2026-11-29 15:41:35 UTC recorded
908,368 KiB visible memory, 460,220 KiB MemAvailable and 473,404 KiB used
swap. The cumulative OOM counter was zero. Active Alpaca, Binance execution
and observer services respectively used 40,181,760, 94,953,472 and 27,136,000
bytes of cgroup memory, with zero recorded restarts. Existing health and backup
units included failed states; no service was restarted or altered for this task.
Candidate resource execution therefore remains local rather than adding load to
the ongoing production observation window. Capacity follow-up reuses the existing
runtime capacity/observation tools and bounded samples; no second collector is
introduced, and minute-level sampling is not evidence of short worker peaks.

Local 2-vCPU, 1-GiB bounded scheduling completed all eight distinct decisions
without duplicate dispatch at each tested width. Sequential execution used
231.5M peak memory, 74.829 seconds orchestration and 14.444 seconds service CPU;
two workers used 364.6M, 25.368 seconds and 12.875 seconds CPU; four workers used
398.8M, 26.468 seconds and 20.064 seconds CPU. All three cgroups reported zero
swap. These measurements include package installation and process startup, and
are not controlled warm-cache latency comparisons or live-service coexistence
measurements. Sequential scheduling is the current low-memory candidate.

A further local run capped total cgroup memory at the production-visible
930,168,832 bytes, disabled cgroup swap and retained a touched 438-MiB memory
floor approximating the snapshot's nonavailable host memory. All eight distinct
decisions completed once; service runtime was 69.766 seconds, CPU 15.520 seconds,
peak memory 670.3M and swap zero. The floor is a synthetic memory-pressure
surrogate, not a replica of service CPU, I/O or market-event behavior. Production
service coexistence and event-latency verification remain deployment checks.

Five new private deployment candidates declare `feed=sip` and
`reference_source=ALPACA:sip`, retain the independent `^SP500TR` benchmark and
`nav_adjustment` input, and use the latest retained candidate frozen models.
The initial SIP-bound fractional candidates preserved the complete serialized
decision on one retained verified input each after declaration/account binding.
The later whole-share candidates instead preserve original signal diagnostics
and apply the separately measured raw-step conversion described below. Neither
comparison alone establishes full provider preparation.
An official GET-only asset refresh at 2026-11-29 15:46:39 UTC returned all 39
assets active, tradable and shortable. None of the asset responses supplied an
explicit quantity increment; quantity-step qualification must use the existing
broker rule contract rather than infer a step from the shortable flag.

The occupied-capital regression identified and repaired SELL-only reduction
validation: short-cover BUY plans now qualify using persisted admission-time
inventory, while increasing, cross-zero and unowned-symbol plans are rejected.
The initial targeted capital and execution regression run passed 86 tests in
71.48 seconds. Legacy quantity-delta plans retain reconstructible original
inventory; legacy direct/weight-only plans without this provenance cannot qualify
as an explicit reduction-plan receipt.

Applying the financing lifecycle to a private copy of retained eight-strategy
execution state exposed a genuine scale failure before any charge was posted:
its full historical snapshot exceeded the 8-KiB strategy-metadata admission
limit. Structured financing snapshots now enter the existing event journal with
immutable identity and storage-budget enforcement, without changing the global
metadata limit. A separate same-observation restart defect after official fee
posting was repaired by recognizing only exactly journaled receipt-backed cash
projections; unexplained mutations still fail identity validation. The financing
regression run passed 37 tests in 45.08 seconds, including oversized capture and
historical replay, official replacement and restart.

The copied real eight-strategy state subsequently completed lifecycle capture and
restart. Its eight sleeves all had nonnegative cash, so it generated zero funding
charges. This proves the scale failure is repaired, not nonzero financing
attribution on those actual decisions. Separate synthetic eight-owner tests cover
unequal weights, simultaneous funding and shared-short borrowing, original marks,
partitioned obligations, late/pending and duplicate receipts, restart and
unclassified fees. A further explicitly synthetic boundary scenario uses real
executor fills for eight independently allocated owners: unequal financed SPY
longs and shared IWM shorts produce nonzero funding and borrowing; a half-day
partial short cover creates two historical intervals for each cost. Exact
cash-deficit and short-notional owner weights are asserted, followed by one
partition's official settlement, residual simulated obligations, an unattributed
receipt and restart without duplicate charges. The integrated financing run
passed 38 tests in 50.92 seconds.

The extended scenarios additionally transfer actual capital during the partial
close interval and apply one or two independently identified same-time shared
short splits. Reconstruction uses durable capital posting cuts, actual applied
amounts and evidenced corporate effective times, then requires exact final sleeve
economics before admitting reconstructed accrual segments. Official fees retain
obligation-period owners while their actual cash posting uses its separate
observed boundary. Untimed corporate changes remain pending. Neither these
synthetic orders nor the zero-charge retained state are original-signal fee
chronology.

Outstanding simulated charges now reduce the capital-management economic NAV and
reserve their exact amount from transferable cash without altering official cash,
equity or buying power. Official settlement removes the adjustment/reserve and
posts actual cash once. Flat retirement cannot sweep these reserved obligations.
The capital, existing dynamic-capital integration and benchmark-configuration run
passed 34 tests in 47.02 seconds. The subsequent signed occupied-capital scenarios
use the real offline margin adapter/executor for long, short and mixed positions,
excess rejection, staged transfer, partial reductions, reopen/idempotent advance
and completion. Unpriced pending decisions block only their owner, while another
owner withdraws; capital observation reconciles an uncertain order after broker
acknowledgement loss. The integrated capital suites passed 33 tests in 37.91
seconds. Independent review of liability projection and signed reduction
provenance found no confirmed P1/P2 defect.

The final whole-share deployment candidates retain the original signal records
but explicitly truncate aggregate raw-share deltas toward zero at step one before
V2 validation. Historical packages retain their original fractional declaration.
Five installed candidate samples passed the original signal/state comparison and
separate expected raw-step conversion. On the retained 2026-09-14 sample at the
configured approximately USD 1,000 sleeve size, truncation omitted previous-close
trade notional of USD 404.23 / 444.65 / 744.65 / 151.39 / 275.86 for
v234 / v235 / v242 / d32 / z36 respectively. Every delta in the first three
versions became zero; d32 and z36 retained some whole-share deltas. These are
absolute omitted-order notionals, not realized losses or a performance estimate.
Whole-share capability qualification therefore does not establish execution
equivalence or economic suitability at that capital size. Their retained official assets passed the
existing asset qualifier with a synthetic authorized margin policy/account;
quantity rules were step one and the IEX service was rejected. Live account
capital authorization and full provider-prepared activation remain separate.
The signal/package/data/asset and Yahoo-host-configuration regressions passed
56 tests in 17.64 seconds. The Yahoo provider is now selectable through the
existing host benchmark configuration, without replacing the local provider.

The frozen candidate artifact's latest monthly model is November 2026, effective
from signal date 2026-11-02 with label maturity 2026-11-02 and training cutoff
2026-10-26 (504 training days, 3,851 rows beginning 2024-10-22). Its provenance
records authorized SIP/all acquisition at 2026-11-29 14:34:48.724568 UTC and
original Yahoo total-return acquisition at 14:39:24.591166 UTC. These are
current-vintage snapshots, not historical point-in-time acquisitions. The frozen
artifact does not establish December 2026 model coverage; workers must not train
or silently extend it. Native instances retaining an IEX declaration must keep
their existing service/feed path rather than inherit a global SIP switch.

The final committed-runtime candidates all passed retained-input preparation
through production `MarketCache`, `MarketDataService`, `prepare_history` and
`StrategyData` history/reference preparation: 39 assets over 252 sessions using
SIP raw/adjusted pairs, with 252 independent original Yahoo benchmark records.
Trading/reference pools were 13/26 for v234, v235 and v242, 14/25 for d32 and
7/32 for z36. All five complete event attempts stopped at
`MISSING_EXECUTION_QUOTES`; no decisions were run on fabricated execution inputs.
This benchmark snapshot was acquired 2026-11-28 11:07:41.884203 UTC, distinct from
the November 29 benchmark acquisition used for frozen-model provenance. An official read-only calendar extension supplies the November 30 opening
session and November 27 signal cutoff. Complete installed-candidate event
acceptance still needs execution quotes: the declaration requires quotes, while
these retained inputs contain only history, calendar, assets and benchmark. No
older quote is relabeled as a contemporaneous observation. Historical Yahoo
snapshot replay is also distinct from a live independent Yahoo host acquisition.

The prior pushed head passed all reported CI checks and both merge gates. Its
Codex request did not complete: the connector reported account code-review usage
limits. There is no completed Codex verdict to substitute for that failure.
The integration merges main through `7b4b4bdfddb5c019bd8f53441ade97572aea5fda`;
those concurrent changes are in Binance/research paths, not the capital/financing
implementation. New integration-head checks remain separate from prior-head CI.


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

The signed-execution, synthetic ownership and existing real V69/V179/V182
runtime integration suites passed **30 tests in 247.81 seconds** after the new
production wiring. This includes the existing three-strategy execution and
recovery paths; it is separate from the private eight-strategy sample scenario.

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

## Eight actual-strategy decision samples

Five rebuilt private packages and the native V69/V179/V182 implementations
produced actual decisions from their frozen inputs, each with a USD 1,000 empty
allocation. Their decisions were submitted to one shared same-direction portfolio
executor with eight independent owners. Source sessions were retained: the five
private samples and the three existing samples came from different dates. Quotes
were synthetic execution quotes derived from those source snapshots. This is
cross-date execution compatibility, not a same-date eight-strategy replay.

The normal-fill scenario submitted 24 broker orders. The three trend owners
retained fractional-short blocks; admissible orders and the other five owners'
orders filled with quantity-step residuals. Aggregate broker quantities matched
the sum of owner quantities. Repeated receipts preserved plan identities and did
not submit additional broker orders; persisted holdings survived reopening.

In the partial-fill scenario, one broker order partially filled; the common
executor retained its pending residual and blocked subsequent risk with
`SYMBOL_ORDER_PENDING` / `PORTFOLIO_RISK_PENDING_CAPITAL`. All eight plans remained
waiting, rather than being reported as fully executed. In the lost-acknowledgement
scenario, eight broker orders were submitted; several symbols ended with
`ORDER_REJECTED_RESIDUAL`, and the trend short blocks remained. Ownership,
persisted partial holdings and repeated-receipt identity checks passed; these
results do not establish successful completion of every intended order. Reopened
execution in the partial/lost-ack samples did not duplicate submissions or change
recorded owner holdings. No opposing-direction exception occurred in these
samples; rejected short orders must not be counted as evidence that opposite
positions can coexist. Across the unmodified source intents, nine owner pairs had
opposing directions, totaling 18 owner-pair/symbol overlaps. These are cross-date
sample overlaps, not a historical same-date conflict frequency; the short-order
capability blocks prevented those opposing positions from opening.

## Archived target-direction conflicts

Across all ten pairs of the five private versions, aligned archived target records
contained zero opposite-sign symbol/session conflicts in each of the three windows
(105, 209 and 157 aligned decision dates). This comparison does not model residual
positions after partial fills and does not include the existing deployed strategies;
those execution-state combinations remain part of portfolio integration testing.
No signals were netted or rewritten for this measurement.

## Final-candidate acceptance boundary

The superseded Linux baseline replay was stopped after the confirmed 942 records
for the first two versions; its logs, archives and identities are retained. It is
not required to complete the remaining historical records. The rebuilt candidate
completed all 2,355 installed-package historical records without restarting.

The frozen datasets currently have no session satisfying all eight runtimes'
input requirements: the private delivery ends on 2025-12-31 with only 216 valid
post-listing SNDK observations, while native V69 requires 252 complete observations
for every asset. The existing extended fixture reaches SNDK's 252nd valid session
on 2026-02-24, outside the private delivery. Same-date validation therefore needs
additional authorized market history and causal private-model coverage beyond
that delivery; pre-listing NaNs must not be filled to manufacture eligibility.
A separate current-vintage SIP/all snapshot now supplies 47,208 rows across the
39 assets. Its 1,231-session training calendar, 2022-01-03 through 2026-11-27,
matched the separately acquired original Yahoo `^SP500TR` series exactly. Each
asset had contiguous supplied sessions after its first observation; SNDK retained
its missing prefix and had 450 sessions from 2025-02-13, while SHEL began on
2022-02-01. Positive finite OHLCV checks passed. The existing local monthly Ridge
trainer produced 47 models with unchanged parameters and coverage for every
month from February through November 2026. The three trend configurations share
these training inputs and therefore share the resulting model artifact. These
artifacts are separate from the historical acceptance packages. Across 11 Monday
execution sessions in September–November 2026, all five direct-entry comparisons
passed (55 version/session samples); original training and frozen inference had
zero target-weight difference and matching ordered orders and state. Independently
installed candidate ZIPs then passed the same 55 samples through isolated workers
with bounded history: maximum absolute target error was 5.828670879282072e-16,
ordered orders passed the unchanged research tolerances, checkpoint state matched,
and raw quantity deltas matched conversion using actual SIP raw/adjusted close
ratios. These are empty-holdings USD 1,000 signal samples, not eight-instance
execution or portfolio-conflict frequency evidence.

## Pending acceptance work

The rebuilt releases tied to `bcf2274968f13fcb87ce672501ab83d82daaf263`
completed the full 2,355-record Windows installed-package replay successfully,
with explicit zero financing adjustment for archived account inputs and separate
result files from the immutable Linux baseline. Each version passed 471 records;
all ordered orders passed the original research tolerances. Maximum absolute
target errors were 1.7763568394002505e-15 (v234), 1.9984014443252818e-15
(v235), 2.040034807748725e-15 (v242), 1.915134717478395e-15 (d32), and
2.609024107869118e-15 (z36), below the 1e-10 acceptance threshold.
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
Five rebuilt packages completed concurrent installed-worker decision samples under
Linux `CPUQuota=200%` and `MemoryMax=1G`: elapsed orchestration time **10.449 s**,
service runtime **10.748 s**, CPU consumed **9.762 s**, peak cgroup memory
**355.2M**, swap **0B**, and all child processes exited successfully. Each host
loaded only its bounded 252-session event, not the full research dataset. This
measures concurrent signal generation, not broker execution or sustained service
capacity.
A second constrained run invoked each of the five packages three times, retaining
fresh-worker isolation on every invocation. All 15 decisions succeeded in
**12.025 s** total orchestration time; service runtime was **12.325 s**, CPU
consumed **15.529 s**, peak memory **517M**, and swap **0B**. Subsequent calls do
not reuse a private signal process; this is repeated bounded-event sampling, not
a long-duration service observation.

The existing production-host snapshot at 2026-11-29 11:00:11 UTC records
908,368 KiB total memory, 487,680 KiB available memory, 472,076 KiB used swap
and a cumulative OOM-kill count of zero. It is retained separately from the
isolated five-instance samples: these measurements do not establish an
eight-instance decision peak alongside the production services, and historical
per-service memory peaks cannot be added to reconstruct a simultaneous peak.

An isolated local Linux eight-process run under `CPUQuota=200%` and
`MemoryMax=1G` completed all five installed private-worker decisions and three
native decisions successfully: orchestration 12.360 s, service runtime 12.437 s,
CPU 15.794 s, peak memory 1007.3M and swap 0B. The measurement harness loaded
full training-history JSON in each native process only to obtain current
adjustment ratios. Removing that unnecessary load yielded a second successful
run: orchestration 10.779 s, service runtime 10.847 s, CPU 14.251 s, peak memory
939.8M and swap 0B. A single-session-input run then removed the harness's
unnecessary decoding of all 11 archived events before selecting one: all eight
processes succeeded in 9.466 s orchestration time, service runtime 11.157 s,
CPU 12.857 s, peak memory 661.9M and swap 0B under the same limits. Input-file
preparation is included in service runtime but precedes decision orchestration.
These isolated measurements do not establish coexistence capacity with existing
production services.
- TODO: complete eight-instance resource acceptance alongside the existing services.
The five-instance constrained samples above remain valid and are retained. The
superseded Linux historical replay is stopped. The completed final-candidate
Windows replay took 1,608.315 seconds for v234, 1,443.791 for v235, 1,491.824
for v242, 1,597.134 for d32, and 1,302.232 for z36. Across all version/window
combinations, mean worker times ranged from 1.663 to 2.437 seconds.

Eleven September–November 2026 sessions now have same-date decisions for all
eight strategies on the authorized snapshot. The five private decisions came
from the installed candidate samples; V69/V179/V182 used their native entrypoints
with the matching frozen artifact. Execution used synthetic previous-close raw
quotes and the existing offline broker, not next-open fills. Across 88 instance
samples per mode, normal fills submitted 346 orders: 52 plans completed and 36
were blocked. Fractional-short rejection appeared in 106 owner/symbol samples.
Partial fills submitted 65 orders: 60 plans remained waiting, 25 were blocked and
3 completed; pending-symbol and pending-capital reasons were retained. Every
scenario reconciled aggregate broker positions with independent economic owner
holdings, preserved receipt idempotency, and restored holdings exactly after
restart. No executed direction conflict occurred in this fixed owner ordering;
rejected short orders must not be counted as evidence of compatible signal
intent. These are independent empty-holdings samples, not a sequential portfolio
replay or completed partial-order lifecycle.
Original submitted order intents had no opposing owner/symbol pairs on any of
these 11 sessions. The 106 fractional-short blocks represented USD 2,444.93 of
summed independent-sample previous-close notional, not realized P&L loss.
Reversing all eight owners preserved normal-fill holdings in all 88 instance
samples, with the same 346 orders and 52 complete / 36 blocked plans. Under
partial fills, 24 of 88 owner holdings differed from forward ordering; reverse
ordering submitted 30 orders and left 61 waiting, 24 blocked and 3 complete plans.
Ownership reconciliation, idempotency and restart checks passed in both orders.
Explicit remaining-fill injection followed by execution and restart processing
passed all 11 sessions in each owner order. Both orders produced 346 total broker
orders, with unique client-order identities, exact persisted holdings before
restart progression, and reconciled broker/economic holdings after progression.
Restart legitimately submitted 238 additional orders in forward order and 234 in
reverse order as earlier reservations cleared; a blanket no-new-orders assertion
was inappropriate for these nonterminal plans. Recorded plan phases precede the
last restart progression and are not final-completion counts.
A flat eight-owner offline account also completed an actual CapitalManagement
USD 100 transfer from v234 to v235. Repeating the same request was idempotent,
broker cash remained unchanged, and reopening the portfolio database retained
USD 900 / USD 1,100 owner cash. Installed private candidates on 2026-09-14 used
these actual amounts as initial NAV/peak; the other three private owners retained
USD 1,000. For all five candidates, a USD 3 simulated NAV adjustment with unchanged
spendable cash produced exactly the same decision and state as a matching settled
cash debit. This tests a flat transfer and signal-input settlement equivalence;
occupied-capital transfers and eight-owner financing attribution remain separate
acceptance work.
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
A GET-only probe using the existing service credential successfully queried all
39 official asset records. Both explicitly selected IEX and SIP historical feeds
returned HTTP-successful adjusted daily history for 2025-01-01 through the
completed 2026-11-27 session, with 18,614 rows each. Full responses are retained
privately. All 39 official assets were active and tradable, including the verified
NYSE `BRK.B` mapping. A separate raw-history query and official calendar query
established 9,828 aligned raw/adjusted symbol-session pairs per feed for the latest
252 sessions, 2025-11-26 through 2026-11-27. OHLCV values were positive and finite,
and close adjustment factors were positive and finite. The original total-return
benchmark matched those same 252 sessions exactly. SNDK had 450 supplied sessions
in the wider query. This resolves current market-history availability; it does not
supply missing private causal model coverage or qualify a release configuration.
Acquisition times remain actual observation times, not historical PIT timestamps.
No service configuration or broker state was changed.

The existing production benchmark file was read directly: it contains 252
complete session records from 2025-11-26 through 2026-11-27, with original
Yahoo `^SP500TR` chart provenance. Acquisition and record observation time are
2026-11-28 11:07:41.884203 UTC; the last signal cutoff is 2026-11-27 18:00 UTC.
This is available input for subsequent execution, not evidence that this data
vintage was known at earlier historical signal times. No ETF or price-index
substitute was used.

Outstanding simulated financing obligations now enter the declared allocation
`nav_adjustment`, using the existing economic-charge journal at the broker account
observation time. The signal adapter adds this signed amount to research NAV,
without changing spendable cash. The focused settlement integration test passed:
a simulated obligation reduces research NAV only, its matching broker settlement
replaces it with an actual cash debit, and future obligations are excluded.
The accompanying signal-runtime/package tests passed, including nonzero NAV
adjustments with unchanged raw-order conversion. All five private release manifests
were rebuilt against commit `bcf2274968f13fcb87ce672501ab83d82daaf263`, separately
from the earlier archives. Installed rebuilt-package samples passed simulated /
settled financing decision-and-state equivalence, unchanged simulated-charge cash,
same-week nondecision behavior and exact forced-decision restoration after reload.
The completed 2,355-record final-candidate historical replay used these rebuilt
releases and explicit zero financing adjustment for archived accounts; the
boundary samples above separately exercise financing and restoration behavior.

Private source, exact configuration, model artifacts, frozen data, original ledgers
and finished strategy archives remain outside this public repository. Historical
reproduction does not remove retrospective universe selection or fixed adjusted-data
vintage bias, and does not authorize account risk or production promotion.
