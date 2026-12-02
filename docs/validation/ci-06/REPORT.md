# CI-06 — workflow consolidation

## Measurement scope

Baseline: `f67751d25dc48d6760b3d1c290a8be2924219d91`.

The protected status is `FactorLab trusted merge gate`, published by GitHub App `5670895`. Repository ruleset `26809886` requires this status only. The PR workflow remains its sole publisher; the full-validation gate is not a substitute for that status. No repository settings have been changed.

## Draft and formal validation lifecycle

Draft PR events use one Ubuntu Python 3.13 lightweight job: reconstruct the immutable event merge with the trusted base tool, then compile Python sources without importing candidate code or installing project dependencies. Draft runs do not select full validation families, enter protected environments or publish a trusted success. `ready_for_review` triggers the existing formal risk-selected validation and sole App-bound publisher against the current PR head; subsequent ready-state synchronizations retain formal validation. `converted_to_draft` cancels superseded formal execution through the existing PR concurrency group and returns to lightweight validation. No approval step is added.

The Draft/formal lifecycle contracts, risk contracts and candidate-identity wiring passed **108 tests**; Actionlint 1.7.12 passed all workflows with external shellcheck/pyflakes integrations disabled.

The change takes effect for PR-target execution only after the workflow reaches the trusted base branch. Until then, development changes are validated locally and batched before push; manual dispatch remains an explicit diagnostic operation, not a per-commit substitute. Final ready-state HEAD must receive the existing trusted merge status from actual necessary acceptance.

Run audit retains CI-06 manual run `46718572425`, the first unified acceptance run with the independent-control fix, and CI-05 `46717028443`, the final Fast/Current dependency validation. Earlier CI-06 manual runs are already completed or cancelled. Superseded Draft full run `46720447816` was selected for cancellation; it adds no unique acceptance beyond the retained diagnostic run. No equivalent replacement run is dispatched for lifecycle wiring. GitHub API rate limiting temporarily interrupted CI-05's existing-run watch and artifact retrieval. The retained run subsequently completed successfully on all four platform/Python combinations, and its final artifacts are integrated from `28007c70`; no replacement acceptance run was needed.

## Initial consolidation

CI-01's merged necessity audit (PR #324, main `c3e46e59`) is integrated. Its retired migration and diagnostic tools have no remaining workflow calls; retained packaging/archive validators remain in use.

The PR workflow compiles executable requirements into its existing risk document before identity sealing. Cloud, disaster-recovery and Grid workflows are called from that plan rather than independently triggered on PR paths. Their results now participate in the existing trusted merge decision. The integrated precise selector supplies environment-specific targets and specialty capabilities directly; the transitional V2 path-filter adapter has been removed.

Inert documentation with no executable consumer does not start Fast or Targeted jobs. An empty targeted selection does not start a runner merely to produce a no-additional-tests receipt. Missing, failed, cancelled or unexpectedly skipped selected jobs remain failures. The workflow plan is sealed alongside existing candidate identity and sharding evidence.

Cloud software, real Linux systemd, lightweight mailbox, resource acceptance and recovery have separate selection switches. Existing Python/platform coverage and native dependency-profile coverage are retained in this initial change. Disaster recovery retains the x64 snapshot → native ARM64 restoration dependency. Grid retains Windows/Linux economic parity. Candidate execution has read-only repository permissions and receives no status-publishing credentials.

Full validation includes the cloud, recovery and Grid execution units for periodic/tag/manual acceptance. Historical fixed-reference locking diagnostics, the historical partition and migration-era coverage comparison are now explicit `historical_diagnostics` opt-ins, outside current release acceptance. They retain their actual failures. Current lock acceptance remains required.

Removed: `.github/workflows/factorlab.yml`, a manual wrapper that only called full validation. The same operation is available directly through `factorlab-full.yml`. Removed automatic specialty PR triggers and obsolete development-branch push triggers. No historical diagnostic executable has been deleted in this initial change.

## Trusted-base integration prerequisites

Normal PR validation run [46885646292](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46885646292) for candidate `2d17c9ce2909929446600fb7b630335a2456567e` exposed two remaining trusted-base incompatibilities after isolated selector import repair #330 reached main: the standalone Targeted job consumed a full environment row, and Linux execution included the Windows-only Credential Manager node. The latter produced 318 passed / 1 skipped, which correctly failed exact execution evidence.

Narrow prerequisite [PR #332](https://github.com/Wind-Maker1001/FactorLab/pull/332), commit `605599c6`, routes only nonempty targeted environment rows and preserves Python/OS/architecture identity. Its exact Windows node contract excludes that node on Linux while retaining its Windows execution obligation and portable tests in the same file. The publisher accepts Targeted skipping only when the trusted plan explicitly requires none. Selector, platform evidence and gate regression tests passed **158 tests**; executable matrix routing cases passed **3 additional tests**. The prerequisite is published and awaiting main integration; normal final-candidate acceptance depends on that trusted-base update.

## Integrated candidate failure and repair

PR run `46726766138` at `4ea9cfe8` failed Fast's financial-gates suite: 635 tests passed and two `test_production_v2_complete_synthetic_receipts` parameters failed. Their archived-inventory fixtures omitted the newly required Windows platform exclusions and generated execution for excluded POSIX nodes. The fixture now retains complete inventory/weight binding, records exact trusted exclusions, and emits execution/JUnit/counts only for applicable nodes. Production aggregation checks are unchanged. Python 3.13 validation of V2 weights, trusted shards and platform aggregation passed **253 tests**, including both failing parameters.

## Hosted failure propagation

Replacement run `46714587825` reached real execution. Fast failed because the fixed independent verifier and its test fixture still required the deleted `factorlab.yml` wrapper. Current's six shards and unfinished cloud/Grid work were cancelled by the shared family matrix; the coverage verifier was also cancelled. This is failure-propagation evidence, not successful full coverage or a paired performance sample.

The verifier's source inventory now includes the entire workflow directory instead of the retired wrapper. Tampering contracts target the live PR workflow and reusable task executor; no historical anchor is locally reissued. Independent security contracts passed **49 tests**, with the additional reusable-executor tampering case passing separately. Fix `973393b9` was pushed and dispatched in [run 46718572425](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46718572425).

The failed observation lasted **544 seconds**. Its first failed step completed **519 seconds** after workflow creation. All **16 cancelled entries** finished **2–17 seconds** after the failed Fast job completed. The export contained 163 scheduler entries, including 132 skipped; 30 observed queue samples had P50/P95 **43/362 seconds**, with one unassigned cancelled entry lacking an actual runner start. Observed runner execution totals **6,614 seconds**, but remains marked incomplete rather than assigning synthetic timestamps to that entry. These are single failed-run observations, not successful-regression latency or an A/B reduction. The reusable timing analyzer now also reports cancellation-delay quantiles measured from the first observed failed step and observed runner seconds consumed after that failure, including cleanup. Earlier cancellations are not attributed to a later failure; unfinished intervals remain incomplete. These step-relative delays differ from the failed-job-relative 2–17 seconds above. For this run, cancellation P50/P95 from the first failed step were **15/24 seconds** (16 samples); observed runner execution after that step totalled **262 seconds** across jobs. The analyzer's **17 tests** passed, including cancellation before failure, cleanup, unfinished intervals and successful runs.

## Integrated dependency A/B evidence

CI-05's retained run `46717028443` compares pip and uv against the same candidate `74076699f1546c3bb1ba6f444b730fc4f9243639`, profile, OS, architecture and Python within each runner. Values below are cold environment preparation (venv + install + dependency check); each cell is one observation, not a population percentile. uv bootstrap is separate (observed 3 seconds Linux / 7 seconds Windows), and cache restore is not included. Raw evidence is retained in `docs/validation/ci-05/ci05-*-final.json`.

| Environment | Fast pip / uv | Current pip / uv |
| --- | ---: | ---: |
| Linux Python 3.13 | 34.74 / 9.32 s | 50.54 / 12.93 s |
| Linux Python 3.14 | 38.58 / 8.74 s | 59.00 / 13.98 s |
| Windows Python 3.13 | 37.30 / 10.32 s | 59.52 / 17.70 s |
| Windows Python 3.14 | 40.37 / 8.80 s | 62.14 / 19.03 s |

These are installer-stage paired results, not the final consolidated workflow A/B or cumulative runner reduction. The 50% objective is a reporting target, not an additional merge gate.

## Successful unified diagnostic

Retained manual run [46718572425](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46718572425), candidate `973393b952e10f1e113520a97aaf975539a0d9a9`, completed successfully. It exercised the unified family dispatcher before precise-selector/minimal-environment integration. It was non-authoritative measurement and publishes no trusted merge status. Timing details are in `UNIFIED_DIAGNOSTIC_TIMING.json`.

| Metric | Observation |
| --- | ---: |
| Wallclock | 1,826 s (30 min 26 s) |
| Scheduler entries / runner jobs / skipped entries | 163 / 31 / 132 |
| Cumulative runner execution | 13,866 s (231 min 6 s), complete |
| Runner queue P50 / P95 | 2 / 463 s, 31 jobs |
| Installation-labelled cumulative time | 1,645 s, 37 steps |
| Slowest Current shard | 1,727 s |
| Shard max / mean | 1.293 |
| Observed executing concurrency peak | 16 |

The baseline below uses another candidate and only the PR workflow, whereas this run includes consolidated specialty execution. Their wallclock and runner totals therefore do not establish a paired reduction; in particular, the higher observed runner total is retained rather than presented as a saving. This result establishes successful real unified execution, not final integrated-HEAD acceptance or the target latency bands.

## Observed baseline

For candidate `745ed4777ec7f01bfbc518490125dfc10c882db7`, the following executions were independently started:

- [PR validation 46700455699](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46700455699)
- [Cloud 46700459117](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46700459117)
- [Disaster recovery 46700459110](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46700459110)
- [Grid 46700459088](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46700459088)

The PR run's Fast job was created at `17:14:11Z` and started at `17:19:21Z`: **310 seconds of runner queue**. CI control review was created at `17:14:11Z` and started at `17:18:36Z`: **265 seconds of runner queue**. These intervals are not test execution time. This snapshot contained a failed Targeted job and unfinished Current jobs; it is not a completed wallclock sample.

A completed [PR baseline run 46693605288](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46693605288), candidate `1545cf26b8ce64befc4e4a7c427c7beb64ee3d2c`, yielded the following single-run observation. Detailed job/step metrics are in `BASELINE_TIMING.json`.

| Metric | Observation |
| --- | ---: |
| Wallclock (Actions timing endpoint) | 2,811 s (46 min 51 s) |
| Jobs | 15 |
| Cumulative runner execution | 11,299 s (188 min 19 s) |
| Job queue P50 / P95 (15 jobs) | 437 s / 999 s |
| Observed concurrent executing jobs, within this run | 8 |
| Installation-labelled steps, cumulative | 1,186 s |
| Installation step P50 / P95 (13 steps) | 96 s / 150 s |
| Cache-labelled steps, cumulative | 0 s at REST timestamp resolution |

This is not a paired comparison or a population latency estimate. No optimized-arm reduction is inferred from it. Job queue and workflow dispatch delay are separate metrics. Step-name classification does not infer cache hits or equate zero-duration cache steps with a warm cache.

The repository runner API reported zero self-hosted runners. Hosted account concurrency has not been established from this inventory; the observed peak above excludes other concurrent workflows and PRs.

## Validation and integration status

The platform/precise-selector/shard-evidence integration passed **403 tests**, with **2 interpreter-specific skips** under local Python 3.12.7. After removing transitional routing, the precise-only planner passed **25 tests**. Its real selector→planner→platform-runner integration, including all four before/after feature-presence combinations, subsequently passed **29 tests**. Profile wiring, candidate identity, specialty dispatch and shard contracts passed **123 tests plus 6 subtests**, followed by Actionlint across all workflows (external shellcheck/pyflakes disabled). The trusted shard contracts were subsequently executed under Python 3.13.9: **114 passed without skips**, including both previously interpreter-skipped three/four-shard candidate-control isolation cases. These runs overlap and are not additive.

The unified family-dispatch refactor passed **144 workflow-plan, risk, shard and specialty contract tests**, followed by Actionlint 1.7.12 for all workflows. Subsequent task-inventory additions passed a separate **16-test** workflow-plan run. The following dispatch/identity run passed **47 tests** and failed one workflow-location assertion that still looked for moved jobs in the parent workflow. That contract now checks both parent-to-reusable input wiring and pre-execution verification inside the reusable workflow; the focused rerun passed **18 tests**, including manual-dispatch rejection before plan modification. These overlapping runs are not additive.

The workflow/selection/measurement/shard-contract test run passed **152 tests**. A separate identity/trusted-shard run passed **147 tests**, with **2 skipped** because those trusted execution cases require Python 3.13/3.14 and the local interpreter is 3.12.7. These counts overlap and must not be added together. Actionlint 1.7.12 passed for all remaining workflow files, including reusable inputs and expressions; external shellcheck/pyflakes integrations were disabled.

The unified hosted run successfully instantiated after the permission correction. Its exported interim snapshot contained 159 scheduler entries: 131 skipped and 28 non-skipped. Skipped entries have synthetic equal start/end timestamps without a runner; queued entries can also expose a placeholder start while `runner_id=0`. Neither is an observed runner queue sample. The analyzer now separates skipped counts and ignores queued start placeholders; unfinished runner cost and wallclock remain incomplete rather than zero. Fast and Targeted artifacts additionally retain their already-generated dependency inventories for subsequent same-environment coverage-reuse comparisons. Fast is not yet eliminated on full runs: exact collection and environment equivalence must first be established.

The shard classifier now requires a numbered shard name, excluding the actual `three-shard coverage` and `sharded coverage` aggregation jobs from load balance while retaining their runner cost. The timing analyzer's **18 tests** passed, including actual reusable-job naming and aggregation exclusion.

The timing analyzer consumes exported REST run/job/step records plus the run timing endpoint, records incomplete intervals, and reports nearest-rank P50/P95 with sample counts. Same-candidate samples identify their comparison arm explicitly; cache and dependency-install costs remain visible. Job runner queue is measured from job creation to actual job start, separately from workflow dispatch delay. Mailbox parity only compares same-run artifacts and no longer performs checkout, Python setup or identity reconstruction; its producing jobs verify candidate identity.

Distribution inspection executes once inside the existing self-contained `packaging_ci.py` validator; redundant outer workflow calls were removed. Archive rejection and separate wheel/sdist installation validation remain.

Both `ci-control-review` and `ci-merge-publisher` environments admit only the `main` branch. A manual dispatch on the feature branch cannot establish either approval or authoritative publication. Their policies are unchanged.

`factorlab-pr.yml` now accepts an explicit `measurement_only` manual-dispatch input, default false. Only manual dispatch with that input skips the approval and publisher jobs; test execution, identity verification, dependency checks and receipt generation remain unchanged. PR-target events cannot disable publication through this input. Measurement produces no trusted merge status and receives no App credentials. The obsolete `ci/fast-pr-full-validation` push bootstrap was removed. This permits live feature-branch validation without expanding protected environment policies; a branch smoke run is not itself a paired same-candidate A/B result.

Required PR families now run through one fail-fast reusable-workflow matrix. The sealed workflow plan lists each selected family explicitly, including control review when required. The sole publisher independently reconstructs that list from the risk outputs and rejects omitted, malformed or inconsistent tasks, failed/cancelled execution, and unexpected skipping. Empty documentation plans require skipped execution. Superseded whole runs do not publish a late status. Full periodic validation retains non-fail-fast diagnostics. The failed execution described above measured cross-family cancellation; successful final-matrix acceptance and paired performance measurements remain outstanding. Unified execution at commit `4f74d0a4` in non-authoritative [run 46713591685](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46713591685) failed before Job creation: the nested coverage verifier requires `actions: read`, but its new reusable caller had only `contents: read`. The caller now explicitly permits Actions metadata reads; candidate execution retains the reusable workflow's read-only defaults, and no publishing credentials are passed. This startup failure supplies no execution-latency sample. The permission fix passed **21 plan contracts** and Actionlint, was pushed as `bad67720`, and was dispatched in [replacement run 46714587825](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46714587825), pending at initial inspection.

Targeted execution now accepts CI-02's explicit environment rows rather than multiplying a global target list across platforms. Only targeted rows with actual targets allocate runners; Python, OS and architecture identify both runner placement and receipts. Native Linux ARM64 uses `ubuntu-24.04-arm`. Capability-only rows do not produce empty targeted jobs. Full rows continue through the existing Windows Python 3.13/3.14 inventory and coverage verifier. The integrated selector and environment-aware validator now provide the actual targeted environments; no legacy two-platform expansion remains. The environment-routing, identity-wiring, risk and shard-contract run passed **125 tests**; Actionlint 1.7.12 passed all workflows afterward. A subsequent **22-test** plan run and cross-module adapter/validator contract check verified that nonempty explanatory targets on full rows do not start Targeted, mixed full/targeted environments remain distinct, and parameterized node identifiers are preserved. This contract check used the pending environment-aware validator implementation; it is not a hosted execution sample.

CI-02's published selector and environment-aware node validator (PR #328, `ec3b4236`, implementation `2343c5e0`) are merged into this integration branch before upstream merge. The planner now requires precise selection and no longer carries legacy path filters or a fallback two-platform matrix. Capability reasons remain inside the sealed risk document. The second-round executable-provenance refinement (`0d90f913`) is also integrated; selector, node-aware execution evidence, unified scheduling and publisher contracts passed **174 tests** together. The follow-up report-inventory/operational-input distinction and top-level tool import fallback (`1874a178`) are integrated; selector and unified scheduling/publisher contracts passed **117 tests**. CI-02's final eight-case replay evidence (`4bbfe4e7`) is integrated without rerunning historical cases; all **5 replay contracts** passed. Original/second-round selected file counts are #315 626/238, #322 635/340, #282 633/633, #319 632/632, #314 627/367, #308 619/333, #296 600/600 and #303 607/607. Four recovered stdout summaries are distinguished from four complete selections in the retained evidence. These are file-selection observations, not actual parametrized collection or runner savings; unchanged cases and #282's rebound from the first round remain visible.

CI-03's trusted execution implementation (`10244f0f`) is integrated: optional xdist workers use controller-owned execution evidence and retain exact inventory, shard binding, platform exclusions and failure propagation. Serial execution (`workers=0`) remains the default while comparable two-/four-worker measurements are pending. Fast now includes the declared parallel-test dependencies, inherited by Current, because the execution contracts themselves exercise xdist even under the serial default. The combined parallel-execution, timing, trusted-shard, weight-provenance, validation and workflow-plan suite passed **313 tests** on Python 3.13.9. Merge resolution preserved the exact Windows POSIX exclusions rather than replacing them with empty exclusions. Actual collection confirms the examined Fast groups are subsets of Current, but dependency/thread/execution equivalence has not been established, so Fast execution is not removed.

CI-03's publication-lifecycle fix (`29a4f790`) is integrated: staging is renamed only after the resource sampler exits and joins, avoiding a Windows directory-handle race without retries or exclusions. Its complete partitioned-dataset module passed **21 tests with two workers**. Earlier parallel runs remain diagnostic/failed evidence: one passed 11,336 tests but changed report inputs during execution; another kept inputs unchanged but had 11,334 passes and two Windows rename failures. Neither establishes successful comparable acceleration.

The integrated candidate `77070c7d` failed in trusted selection in [run 46735854679](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46735854679), before validation jobs ran: `python -I` could not resolve the selector's sibling `platform_contract` import. The selector now loads the shared trusted contract explicitly relative to its own file, matching the existing Targeted loader without extending the import path. An isolated CLI regression runs from an unrelated working directory.

CI-03's subsequent measurement evidence (`ad65580a`) is integrated. Serial execution of candidate `29a4f790` kept inputs unchanged but finished with 11,334 passes and two failures over 42,873.80 seconds. Windows sleep/resume events identify a UTC 00:29:01.873–09:51:51.440 suspension on 2026-12-02 and a 33,762,908 ms clock correction, matching the affected test's 33,766.442-second duration; another sleep lasted approximately 26 minutes. The affected module subsequently passed all **20 tests in 58.82 seconds** without source changes. This interrupted run is retained as failed evidence, not adjusted into a successful performance sample. Production clock and timeout contracts remain unchanged.

TODO(CI-03): Obtain a continuously awake measurement window and complete same-candidate serial/two-/four-worker comparisons before recommending parallel defaults. No host power settings have been changed.

The current-platform evidence fix (PR #327, `131a2cc0`) is merged into this integration branch before upstream merge. The Full gate requires `current-posix` alongside the consolidated cloud/recovery/Grid jobs, without restoring retired historical diagnostics as release requirements. Windows current must report the exact POSIX exclusions without claiming full execution. For versions that introduce the mapped mailbox feature, PR selection must require the corresponding Ubuntu targeted row whenever current is required, independently of changed targets. Presence in either base or candidate establishes that obligation; deleting an introduced file or mapped node must fail. If neither version contains the feature, no such execution obligation exists. Full periodic/tag/manual validation must require its own `current-posix` Ubuntu 3.13 job and evidence, since it does not run the PR selector; versions predating the feature explicitly report `NOT_APPLICABLE` with empty targets rather than claiming execution. The pending implementation preserves separate applicable-inventory and full-inventory union assertions; no skip relaxation substitutes for Linux execution.

CI-04's classification retains related financial, conservation, checkpoint/migration and short-sequence Paper/native parity contracts on ordinary PRs. Historical duration alone is not an exclusion rule: native cold compilation can dominate first-call timings. The three continuous-history capacity parameters in `tests/research/test_grid_batch_dynamic.py` remain selected through CI-02's dependency closure when their production consumers change. No separate slow-test exclusion table or CI-04 capability is introduced.

CI-04's production optimization (PR #329, `dcf411c6`) is integrated: incremental Paper history persistence, research pair batches and associated execution changes retain the existing selector and workflow obligations. Its first complete focused run reports **145 passed and 2 failed**: both failures require unavailable historical Git objects (`48ea4dd8…`, `39eecf869…`), and the protection assertions remain unchanged. Three original-scale ATR runs took **23.024/28.375/40.940 seconds**, with terminal state, trace, fills and events exactly matching the original implementation. Shared load and the outstanding repeated full baseline are recorded in CI-04's report; these observations do not establish an overall 50% reduction.

The final local cross-package integration run passed **134 tests** on Python 3.13.9, covering requirement profiles, unified workflow planning, precise risk selection, Targeted execution evidence, platform-aware weight receipts, batched redundancy calculations and incremental Paper persistence. CI-02's final main-integration commit (`1a93a242`) is included; Targeted uses the shared platform contract. The unused `current-parallel` profile was removed because Current already includes the dependencies needed by the parallel execution contracts; worker activation remains a separate execution choice.

TODO(CI-04): Incorporate the remaining comparable repeated measurements when available.

CI-05's implementation and final retained evidence (PR #325, through `28007c70`) are integrated. PR and Full execution use profile-specific cold uv 0.9.5 installs without restoring bulk download caches; precise matrices, identity verification, dependency inventories and isolated package checks remain. Package builds use explicit build dependencies and `--no-isolation`; the packaging validator retains its separate wheel/sdist environments. Cloud deployment and locked dual-market environments retain their distinct requirements; ARM64 snapshot restoration retains only its numerical dependencies. Grid's isolated profile trial exposed a missing native compiler (18 passed, 19 failed with missing `ziglang`); its minimal profile now extends locking with the existing pinned compiler. The same isolated Python 3.13.9 environment then passed all **37 Grid input/numeric-boundary/funding tests**, including native CPU execution, and `pip check`. Final profile/specialty contracts passed **66 tests plus 6 subtests**, followed by Actionlint; the isolated runtime profile also passed **77 cloud/storage/recovery regressions** and `pip check`. These are local integration results, not new hosted performance samples.

The corrected isolated selector passed in [run 46761940796](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46761940796). That run then failed in Windows Python 3.14 packaging after distribution inspection passed: the workflow supplied bare `--uv uv` to a path-valued argument, which resolved inside the candidate directory and caused `WinError 2` when starting the installer. PR and Full package callers now pass PowerShell's resolved executable path, `(Get-Command uv).Source`, preserving separate wheel/sdist environments and validation. The remaining active families were cancelled by the unified fail-fast matrix; their cancellation is not reported as independent test failures.

Unified [run 46777606974](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46777606974) failed Linux Python 3.13 Targeted evidence with **316 passed and one skipped**: the selected Credential Manager node requires Windows. The shared platform contract now identifies that exact Windows-only node and excludes it only on non-Windows Targeted execution, leaving the file's portable tests selected. Capability selection preserves a Windows Python 3.13 execution obligation for the node; Windows Current's POSIX-only exclusions remain unchanged. Selector, actual Targeted pytest evidence, isolated CLI and shard regressions passed **270 tests**, with **12 interpreter-version skips** in trusted-execution cases; those 12 cases were separately exercised successfully on Python 3.14 as described below. Separately, automatic PR [run 46777590075](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46777590075) exposed six Python 3.14 fault-injection fixture failures: the fixture injected faults into `tests/a.py` but executed fixed shard zero, which need not contain that node under the version-specific weights. The fixture now chooses the shard containing the fault node from the sealed plan and asserts its presence in the selection evidence, preserving nonzero-exit and failed-receipt requirements. All **12 trusted-execution cases passed on Python 3.14.0** after installing the declared parallel-test dependencies.

Main `71fc504f` is integrated. The cloud workflow conflict preserves unified trusted candidate execution, cold minimal profiles and the separate systemd job, while retaining main's exchange-fixture, bar-revision and signed-mailbox regressions. Main's archived-base fixture isolation is retained alongside exact applicable-platform receipts. The merged workflow-plan and archived weight-coverage contracts passed **44 tests** on Python 3.13.

TODO(CI-06): Complete same-candidate, comparable-environment A/B executions and report wallclock P50/P95, queue, first effective failure, job count, runner seconds, duplicate/unrelated test reductions, cache/install time, slowest shard/load balance, coverage and failure propagation. The initial consolidation has no measured claim of a 50% runner reduction or attainment of the target latency bands.

PR and Full shard aggregation now perform one pattern download per aggregation instead of six/eight separately enumerated downloads, retaining the exact artifact-manifest and coverage checks. Aggregation does not allocate a runner after its required shard matrix has already failed or been cancelled; the existing final gate still rejects missing required coverage.

The initial PR run `46708840295` failed during immutable event-merge construction against base `5f68108f82427b2585023f9826f2a57a6cdff477`; this is recorded as a real failure, not an optimization sample. Main's platform-execution change was subsequently merged, retaining Windows/Ubuntu targeted execution and conditional selection.

Failure propagation and successful unified execution have now both been observed. TODO(CI-06): Finish same-candidate measurement and remaining aggregation overhead against the final integrated matrix. The pre-refactor manual measurement run [46710643434](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46710643434) was cancelled and supplies no completed latency or reduction result.

CI control approval remains restricted to changes classified as CI control risk. The ordinary business path does not use that environment. Any eventual protection or environment-setting change must retain the existing App-bound required status and be recorded here with its actual outcome.
