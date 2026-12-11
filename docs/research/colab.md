# Colab GPU research jobs

The Linux controller `tools/research/colab_job.py` uses the official
[Google Colab CLI](https://github.com/googlecolab/google-colab-cli), pinned to
`google-colab-cli==0.8.0`. Follow the upstream
[colab-operator skill](https://github.com/googlecolab/google-colab-cli/blob/main/skills/colab-operator/SKILL.md)
for authentication and session operations. On Windows, the preferred research
controller is an on-demand WSL2 Linux environment; the official CLI runs inside
Linux, not natively on Windows. An independent Linux host reached over OpenSSH
is also supported. Keep research control separate from trading execution.
The small shared Azure Standard B2ats v2 deployment has **not passed routine
coexistence qualification**; its optional SSH deployment capability is not a
prerequisite for accepting the independent controller tool.

## On-demand WSL2 control

Use an existing Linux distribution with systemd and Python >=3.12. Keep the CLI
virtual environment, controller scripts, jobs and ADC inside its Linux home,
not a trading service directory. Authorize Google independently in WSL; do not
copy another host's ADC file. Run the same submit/status/logs/recover commands
below through `wsl.exe -d <distribution> -- <linux-python> <controller> ...`.
Copy all three `colab_*.py` scripts together. Research dependencies and simulations
still execute on Colab, not WSL.

If Windows uses a localhost-only proxy, NAT-mode WSL cannot reach that listener
through the Windows gateway. Mirrored networking can expose the existing
localhost proxy to WSL; changing networking requires an explicitly scheduled
WSL restart. Set `HTTPS_PROXY`/`HTTP_PROXY` to the working Linux-reachable proxy
before authorization and submission. The submit command copies standard
uppercase/lowercase proxy environment variables through sudo's explicit
`--preserve-env` allowlist and into the transient unit by name, without
including their values in the systemd-run command line. Proxy
configuration is not a credential-transfer mechanism.

WSL is needed only while controlling a job. Keep a WSL foreground session open
through completion and release: systemd services alone do not guarantee WSL
instance lifetime. Closing a terminal is not cancellation, and terminating WSL
is not cleanup. After the task is released, the foreground session can exit;
no research controller daemon or permanent WSL keepalive is installed. Never
use `wsl --shutdown` while another workload uses a distribution. After an
unexpected host/WSL shutdown, start WSL and invoke `recover` before submitting
another job.

## Host setup

Install the CLI in its own Python >=3.12 environment. The controller uses only
Python's standard library and does not require installing FactorLab on the
control host. Keep its environment, task directories and Google credentials
separate from trading service environments and state. No trading credential is
needed. Use an account able to run `sudo -n systemd-run`; the submit command
creates a transient per-job service under the submitting Linux UID, with a
256 MiB memory limit, no cgroup swap, 25% CPU quota and CPUWeight=10.
No persistent scheduler is installed. Copy `colab_resources.py` alongside the
controller; it records task-scoped procfs/cgroup evidence in `resources.json`
and one-second system samples in `resources.jsonl`. These limits were measured
on Standard B2ats v2; system-wide pressure still requires operational review,
not merely checking the cgroup limit.

Authorize once on that host:

```sh
gcloud auth application-default login --no-launch-browser \
  --scopes=openid,https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/userinfo.email,https://www.googleapis.com/auth/colaboratory
colab --auth adc usage
```

Protect the resulting ADC file and do not include it in job artifacts. Use the
Google account holding the Colab subscription. `colab auth` is for VM-side GCP
access and is not a substitute for CLI authentication. Drive mounting is not
required.

## Submit and inspect

[Build a wheel from the intended clean Git commit](#wheel-provenance-and-environment).
Copy it and both scripts to a private directory on the Linux host. Colab must supply Python 3.13 or 3.14 for the FactorLab wheel. Dependencies
are installed into Colab, not the trading environment.

```sh
python3 colab_job.py submit \
  --job /absolute/private/jobs/unique-job \
  --colab /absolute/colab-venv/bin/colab \
  --wheel /absolute/factorlab-0.1.0.dev0-py3-none-any.whl \
  --script /absolute/colab_monte_carlo.py \
  --commit <full-source-commit> --gpu L4 --budget-cu 2 \
  --timeout 1800 --paths 1000000 --steps 252 --seed 0

python3 colab_job.py status --job /absolute/private/jobs/unique-job
python3 colab_job.py logs --job /absolute/private/jobs/unique-job
```

Submit returns a systemd unit name and task directory. The task continues after
SSH disconnects. `controller.log` receives CLI output while commands run;
`journalctl -u <unit>` contains controller failures. Local status does not submit
or restart a task. The official CLI has no detached-job subcommand; background
ownership and the wall-clock limit belong to systemd and the controller.

The controller sets the installed kernel client's supported `REQUEST_TIMEOUT=60`
for cold-kernel WebSocket handshakes. Its default 10-second wait can expire
before a healthy Colab kernel starts, producing a misleading connection-lost
error and leaving the CLI process alive ([upstream issue #285](https://github.com/googlecolab/google-colab-cli/issues/285)).
This connection timeout is separate from both the execution idle timeout and
the task's total wall-clock deadline.

Only one Colab account assignment is allowed during a job, because `usage`
reports account-wide consumption rather than a task-specific rate. Existing
assignments cause submission execution to refuse before allocating a new VM.
A nonblocking `flock` at `~/.local/state/factorlab-colab/account.lock` covers
preflight through release, including recovery and manual downloads. A competing
controller exits 75 (`BUSY`) without allocating or releasing anything; process
exit releases the lock. All tasks sharing an account must use the same Linux
control identity. Browser sessions and other hosts are outside this lock, so
the server assignment checks remain necessary.
Requested GPU and the actual `nvidia-smi` hardware are recorded separately.
Allocation of a different GPU is accepted only against its actual account rate;
missing GPU refuses before dependency installation. The native runner receives
`ComputeConfig(device="gpu", allow_fallback=False)`.

The native GBM example uses a single fully invested asset, annual drift 0.08,
volatility 0.2, 252 steps/year and the supplied seed. Its complete default result
is `results/report.json` plus `results/samples.npz` containing terminal values
and maximum drawdowns for every path. Full path histories are not requested.
Copy the entire `results` directory back with SCP. The report contains native
compute evidence, source commit, parameters, dependency versions and actual
GPU information; `job.json` adds lifecycle timing and CU snapshots. Research
starts in a fresh Python subprocess after pip installation, rather than reusing
kernel imports. Loaded NumPy/CuPy and installed dependencies are checked against
FactorLab metadata before simulation. A unique success receipt supplements the
official CLI exit code, since CLI 0.8.0 can return zero after a remote exception.
Keep the
original wheel with the private run artifacts.

## Offline and Linux platform acceptance

Run portable controller behavior checks with
`python -m pytest tests/research/test_colab_job.py` on Windows or Linux.
Real Linux process contention, crash-unlock and BUSY isolation are a separate
explicit platform entrypoint:
`python -m pytest tests/research/acceptance_colab_linux.py`.
Run that entrypoint inside Linux/WSL; it requires `fcntl` and contains no
platform skips. Neither command allocates a Colab runtime.

## Budgets and cleanup

The budget is mandatory and never enables purchases. After allocation the
controller reads the actual usage rate, allows for the display's 0.01 CU/hour
rounding, and sets a total work deadline including elapsed allocation time.
It reserves 120 seconds for cleanup; the explicit timeout can shorten the
CU-derived limit. Each cleanup CLI command has a 20-second timeout.

Colab CLI 0.8.0 exposes no server-enforced per-task CU cap. Its balances/rates
are rounded and account-wide; the controller's deadline is a spending control,
not an exact billing guarantee during rate changes, host failure or a backend
that refuses release. `usage_before`, `usage_allocated` and `usage_after` retain
observed account values; balance differences must not be described as exact
job consumption. A task refuses further work if the rate cannot be determined.

When research execution fails, the controller first attempts to download the
same `report.json` and `samples.npz` contract before releasing the runtime.
Scripts must write their failure evidence to those paths themselves. Retrieval
uses the remaining work deadline, preserves any files already downloaded and
never converts execution failure into success. `failure_artifacts_downloaded`
records a complete transfer; `failure_artifact_error` records a failed transfer
separately from the original execution error. Cleanup failures also retain the
original execution exception while recording `cleanup_error`.

Execution, transfer failure, SIGTERM and work timeout enter cleanup.
`ExecStopPost` also invokes recovery after the transient service exits. Release
is confirmed by a new official server-side `sessions` listing, including a
check of the endpoint even if it appears under an orphan name. A successful
`stop` message alone does not establish release.

```sh
# Cancel a running task, including its local process, then invoke cleanup.
sudo systemctl stop <unit-name-returned-by-submit>

# Explicitly recover a terminated task's resource, without re-running research.
python3 colab_job.py recover --job /absolute/private/jobs/unique-job

# Download while a failed task's runtime is still available.
python3 colab_job.py download --job /absolute/private/jobs/unique-job
```

Downloads normally happen before automatic release. Once a VM is released,
remote files are gone; recovery does not silently allocate a replacement or
rerun the simulation. `release` is an explicit CLI cleanup alias; use systemctl
stop when cancelling active work.

An allocation can succeed remotely and lose its local CLI record before the
controller learns the endpoint. The official CLI cannot stop an unnamed orphan
by endpoint. That case records `cleanup_failed` and retains server evidence;
it requires inspecting the official Colab session interface rather than editing
CLI state or calling undocumented APIs. Do not stop unrelated sessions.


## Registered batches and placement

### Scope and execution protocol

Provide one versioned manifest for registered research tasks, explicit resource
placement, isolated execution, retained outcomes and downloadable artifacts.
Numerical definitions remain those of the existing Monte Carlo and static-grid
engines. The implementation and actual run status are tracked in the
[validation report](../validation/history/README.md) (original `docs/validation/mc-colab-03/REPORT.md` at `433cd82`).

Tasks execute sequentially in fresh Python subprocesses. An independent task
failure or timeout must not prevent later tasks from running while the batch
still has time and CU allowance. Do not retry a failed numerical execution on a
different backend. Batch outcomes distinguish `SUCCEEDED`, `FAILED`,
`TIMED_OUT` and `NOT_STARTED`; the aggregate is `SUCCEEDED`, `PARTIAL` or
`FAILED`. A non-success aggregate returns a nonzero CLI exit status even when
some tasks completed successfully.

The authorized cloud envelope for this study is **10 CU total**, including
failed attempts, setup, execution, transfers and release. It is not 10 CU per
submission. Before another submission, deduct prior consumption and outstanding
reservations from that envelope and set its manifest budget no higher than the
remaining allowance. For new campaigns, pass the same `--campaign-root` and
`--campaign-budget-cu` to every submission. Sibling immutable job identities and
retained `job.json` usage receipts account for reservations and settled charges;
unsettled allocations block further cloud allocation. These flags do not grant
account authorization. Continue independent tasks after
failures within the remaining limits; budget exhaustion must leave later tasks
`NOT_STARTED`, not trigger a larger allocation or a renewed budget.

### Parallel dispatch and recovery

`factorlab-research dispatch --parallel` overlaps the independent local and Colab
lanes. Without this flag dispatch remains local-then-cloud. Task ordering inside
each lane remains sequential; numerical implementations and version-1 manifests
are unchanged. Each lane owns its outputs and failures; the coordinator publishes
the aggregate state. The dispatch timeout is shared rather than renewed per lane.

```sh
factorlab-research dispatch --manifest inputs/manifest.json --output runs/study-a \
  --wheel dist/factorlab.whl --parallel --gpu CPU \
  --campaign-root cloud-campaign --campaign-budget-cu 10
factorlab-research status --source runs/study-a --json
factorlab-research dispatch --manifest inputs/manifest.json --output runs/study-a \
  --wheel dist/factorlab.whl --parallel --gpu CPU --resume \
  --campaign-root cloud-campaign --campaign-budget-cu 10
```

On Windows add an explicit `--wsl-distro` and Linux `--controller-python` and
`--colab` executable paths. The controller is a finite task, not a resident Agent
service. External callers submit manifests and inspect JSON state through these
same commands; MCP is optional and is not required for execution.

`local --resume` retains every issued start and terminal receipt. Verified
successful tasks are reused; unfinished or failed tasks receive fresh attempt
identities and output directories. Input bytes, execution configuration and the
installed implementation must match. Corrupt or missing outputs are not reusable.
A surviving owner blocks a second runner. Old failures and orphaned starts remain
available; recovery does not rewrite their status or financial qualification.
Colab recovery first collects and releases the original allocation, rather than
blindly submitting the same logical tasks again. Interrupted extraction can be
repeated without rerunning remote computation. After usage settles, unfinished
cloud work gets a new controller job within the same campaign. Its original
bundle is restored at the original remote paths: successful task receipts and
outputs are verified and reused, while unfinished tasks receive new attempts.
The controller lifetime can shrink without changing the original manifest's
identity. A controller cleanup without a numerical batch is not workload success.

Worker `resources.json` separates declared budgets, sampled process-tree CPU/RSS,
and enforceable timeout/termination controls. Sampled RSS excludes processes too
short-lived to observe; it is not an OS memory limit. Loaded numerical-library
thread pools are recorded in `environment.json`.

### Manifest schema

Schema version 1 has exactly these top-level fields:

- `schema_version`: integer `1`.
- `commit`: full 40-character lowercase hexadecimal Git commit.
- `timeout_seconds`: positive batch wall-time allowance.
- `budget_cu`: finite nonnegative CU budget; explicit Colab tasks require a
  positive value.
- `tasks`: nonempty ordered list of tasks with unique filesystem-safe IDs.

Each task has exactly `id`, `entry`, `parameters`, `inputs`, `device`,
`memory_budget_mb`, `gpu_memory_limit_mb`, `timeout_seconds` and `outputs`.
Unknown fields and unregistered parameters are rejected. Memory budgets use
positive integer MiB; the GPU limit may be `null`. Task timeouts are positive.
IDs contain letters, digits, underscores or hyphens, start with a letter or
number and are at most 64 characters. Seeds are uint32 values.

| Entry | Allowlisted parameters | Inputs | Normal outputs |
|---|---|---|---|
| `gbm` | `paths`, `steps`, `assets`, `batch_size`, `seed` | Empty mapping | `report.json`, `samples.npz` |
| `bootstrap` | `paths`, `steps`, `assets`, `batch_size`, `seed` | Optional `returns` | `report.json`, `samples.npz` |

Grid project recipes are provided separately by FactorLab-Research as CPU-only
`research_static_grid` and `research_grid_scan` workloads; they are not built-in
Colab entries. See its `projects/grid/README.md` for installation and inputs.

Project-specific benchmark recipes and their CPU Batch provider are distributed
by [FactorLab-Research](https://github.com/Wind-Maker1001/FactorLab-Research/tree/main/projects/monte_carlo).
The public wheel does not supply those recipes. GBM and bootstrap execution defaults are 100000 paths,
252 steps, one asset, batch 1024 and seed 1729. A bootstrap `returns` input is a
NumPy archive containing `returns` and `timestamps`; it is loaded without pickle.
Without that input, bootstrap uses the registered synthetic input generator.
Static-grid definitions are consumed by the existing grid-batch configuration
loader. Its generated prices are evaluated in batches, with terminal rows
written to `terminal.npy`.

`outputs` is a nonempty list of distinct relative file paths. It declares files
that must exist after successful execution; it does not rename the engine's
outputs. A missing declared output fails the task. Additional diagnostics and
partial outputs can still be retained.

Inputs are named mappings to existing regular files beneath the manifest's
parent directory. Use forward-slash relative paths without absolute paths,
traversal, drive prefixes or symlinks. Allowed input extensions are `.json`,
`.csv`, `.npy`, `.npz` and `.parquet`; individual entrypoints impose their own
format requirements. Cloud upload applies additional credential-like and
hidden-path exclusions. Only the manifest and its explicitly declared input
files are uploaded as research inputs, alongside the built wheel. Do not put
credentials in task inputs or include a repository/environment directory as an
input.

Example local manifest, replacing the commit placeholder before validation:

```json
{
  "schema_version": 1,
  "commit": "<full-40-character-lowercase-git-sha>",
  "timeout_seconds": 900,
  "budget_cu": 0,
  "tasks": [
    {
      "id": "gbm-cold-cpu",
      "entry": "gbm",
      "parameters": {
        "paths": 100000,
        "steps": 252,
        "assets": 1,
        "batch_size": 1024,
        "seed": 104729
      },
      "inputs": {},
      "device": "cpu",
      "memory_budget_mb": 8192,
      "gpu_memory_limit_mb": null,
      "timeout_seconds": 300,
      "outputs": ["report.json", "samples.npz"]
    }
  ]
}
```

For a cloud-only batch, use `colab` or `auto` task placement and a positive
batch CU budget within the remaining 10 CU study allowance. An explicit `cpu`
or `local_gpu` task is not silently relocated into a remote batch.

### Placement and numerical backend layers

Manifest placement is `cpu`, `local_gpu`, `colab` or `auto`. It is separate from
`ComputeConfig`, whose numerical device vocabulary remains `cpu`, `gpu` or
`auto`. Local GPU resolves to numerical `gpu`; Colab uses the controller's
explicit `--gpu CPU` or GPU allocation policy. CPU allocation omits accelerator
arguments in the official CLI and requires an observed zero rate before claiming
free execution. Colab is not an additional numerical backend. Explicit placement has no fallback
when the requested resources are unavailable.

`probe_resources(include_gpu=False)` discovers available host RAM without GPU
subprocesses. With GPU discovery enabled, `nvidia-smi` supplies actual GPU names,
free/total memory and utilization; discovery does not import CuPy. Host memory
uses native Windows/Linux facilities, with optional psutil for other hosts.
These are resource snapshots, not guarantees of future availability.

`select_task(task, resources, cloud=None)` returns placement, numerical device,
reason, evidence and conservative host/GPU byte estimates. Unsupported time and
CU estimates are `null`. Memory planning includes model data, assets, steps,
bounded batch workspace, result/summary vectors and overhead; it does not treat
all Monte Carlo paths as simultaneously resident simulation workspace. These
admission estimates are not OS-enforced RSS caps or measurements of CUDA context
memory.

The [MC-COLAB-02 report](../validation/history/README.md) (original `docs/validation/mc-colab-02/REPORT.md` at `433cd82`) supports a
conservative cold CPU default. At 100000 paths, 252 steps, one asset and batch
1024, fresh-process GBM medians were CPU 2.467 seconds versus GPU 3.596 seconds;
bootstrap was 2.297 versus 3.156 seconds. At one million paths and batch 4096,
steady GBM was 17.041418 versus 0.455560 seconds, but that cell has one independent
seed and two warm repeats. It does not establish a cold crossover or a generic
speed factor for other assets, horizons or hardware. Unknown workloads choose
CPU when it fits, with reasons explaining the evidence limit. Fresh task
subprocesses do not establish a persistent warm CUDA worker.

The selector can consider cloud only with explicit authorization and confirmed
availability, host/GPU capacity, startup allowance, active CU rate, balance and
approved budget. Auto cloud additionally requires local GPU pressure
(utilization at least 20 percent or insufficient memory), an explicit throughput
opt-in, or reliable matched full-lifecycle evidence favoring cloud. Requested
GPU tiers and historical successful allocations do not prove present cloud
availability. Selection itself never allocates a runtime. Throughput opt-in is
an advanced selector API option, not an accepted version-1 manifest field. The
manifest CLI accepts observed cloud metadata with `--cloud-state state.json`
for `plan` and `dispatch`; it must contain authorization, actual capacity, active
rate, balance and startup estimates. Without that evidence, `auto` does not
allocate cloud just to discover its price.

### Wheel provenance and environment

Build research wheels with `tools/research/build_research_wheel.py`, rather than
substituting an ordinary wheel build. Its required provenance artifact is
`factorlab/resources/research-build.json`; installed provenance must match the
manifest's full commit before batch execution and in each task worker. The
helper stages `git archive` of the specified commit in a temporary directory,
adds commit provenance and the registered reliability/scale configurations, then
builds a wheel with an isolated build environment. Uncommitted checkout edits
are not included. The output directory must be new:

```sh
python tools/research/build_research_wheel.py --repository /absolute/path/FactorLab --commit <full-40-character-lowercase-git-sha> --output /absolute/path/new-wheel-directory
```

Install the resulting wheel in the execution environment with the
`monte-carlo-native` and `monte-carlo-benchmark` extras; GPU execution also needs
`monte-carlo-cuda`. For example, replace the wheel placeholder with the helper's
actual output. Both CPU research extras explicitly include `packaging>=24,<27`
for installed dependency validation, and the benchmark extra includes
`threadpoolctl>=3.5,<4` for worker BLAS control. These are not part of the minimal
trading execution dependencies. Existing full research locks already pin compatible
packaging versions:

```sh
python -m pip install '/absolute/path/factorlab-<version>-py3-none-any.whl[monte-carlo-native,monte-carlo-benchmark]'
```

Use a compatible interpreter and record the actual installed wheel. Workers
run with `python -I -m factorlab.experiments.research_batch` from isolated work
directories, so an editable checkout is not a substitute for installed wheel
provenance. Each worker records its interpreter, package location and loaded
NumPy/SciPy versions, plus CuPy for GPU execution. Dependency constraints and
loaded-versus-installed versions are validated before numerical work.

### Commands

Run these commands in the environment containing the installed research wheel.
Use new output/job directories. The module CLI and
`tools/research/run_research_batch.py` expose the same batch actions.

```sh
python -m factorlab.experiments.research_batch validate --manifest /absolute/path/manifest.json
python -m factorlab.experiments.research_batch plan --manifest /absolute/path/manifest.json
python -m factorlab.experiments.research_batch local --manifest /absolute/path/manifest.json --output /absolute/path/results/local-run
```

`validate` checks schema and declared input files without executing tasks.
`plan` probes local resources and prints task selection; it neither allocates
cloud nor reserves resources. `local` checks installed provenance, selects each
task and launches isolated workers. The per-task timeout is reduced to the
remaining batch allowance, with time reserved for final bundling. Admission
normalizes omitted Monte Carlo dimensions to execution defaults, derives
static-grid dimensions from its definition and uses the registered benchmark
configuration's dimensions. Schema validation alone is not an execution result.

`dispatch` groups selected tasks into one local batch and at most one cloud
batch, preserving results independently. On Windows, explicitly name the WSL
distribution and its installed controller Python/CLI; for example:

```sh
python -m factorlab.experiments.research_batch dispatch --manifest D:/research/manifest.json --output D:/research/new-results --wheel D:/research/factorlab-0.1.0.dev0-py3-none-any.whl --wsl-distro FactorLab-P8-C03-Debian --controller-python /root/factorlab-colab-cli/bin/python --colab /root/factorlab-colab-cli/bin/colab
```

The controller Python must have the same research package installed. The wheel
packages its matching controller scripts, so dispatch does not require a source
checkout. Explicit Colab selections are revalidated against the live account;
automatic selections require `--cloud-state` evidence before allocation.

Cloud submission uses the existing official-CLI controller on its Linux/systemd
control host, with `google-colab-cli==0.8.0`, authentication and the required
noninteractive systemd privileges already configured. It is not a Windows-local
cloud launcher. Keep the matching manifest and declared inputs together on that
host, along with the provenance-built wheel and controller scripts.

```sh
python tools/research/colab_job.py submit --job /absolute/path/jobs/cloud-run --manifest /absolute/path/cloud-manifest.json --wheel /absolute/path/factorlab-<version>-py3-none-any.whl --gpu L4
python tools/research/colab_job.py status --job /absolute/path/jobs/cloud-run
python tools/research/colab_job.py logs --job /absolute/path/jobs/cloud-run
```

`submit` takes commit, timeout and CU budget from the manifest; conflicting
explicit flags are rejected. Submission starts a transient systemd service.
The controller requires exclusive account allocation, checks balance, allocates
the requested tier and observes actual hardware and active CU rate before
installation. Its timeout must exceed the 120-second cleanup reserve. An
allocation refusal is a failed attempt, not permission to assume another tier
is available or increase the study budget.

The controller installs the wheel and registered extras, uploads declared
inputs and starts the remote batch. It downloads retained artifacts on normal
completion using the original work deadline. After execution failure, retrieval
also uses remaining work time; only an expired work deadline permits up to
30 seconds from the existing cleanup reserve, bounded by the authorized time/CU
lifecycle deadline and leaving 90 seconds for release. Release runs
in cleanup; record server-confirmed release and final usage even if execution
failed. `recover --job ...` and `release --job ...` use the controller's existing
release path; `download --job ...` requests the retained remote result files.
Official CLI session state is private controller data stored under
`~/.local/state/factorlab-colab/sessions/<session>/`, not alongside Windows
artifacts on `/mnt/<drive>`. CLI storage is initialized before paid allocation:
DrvFS inherited permissions can prevent the CLI's SQLite lock from opening even
when artifact files themselves are writable. Keep that native session directory
until server-side release has been confirmed; it can contain runtime credentials.

A batch publishes `report.json` plus `samples.npz`. At batch level the NPZ is an
artifact-byte bundle (`uint8-npz-v1`), not directly the task's terminal samples.
Extract it into a new directory:

```sh
python -m factorlab.experiments.research_batch unpack --source /absolute/path/downloaded-results --output /absolute/path/unpacked-results
```

The bundle index preserves task-relative paths, including each task's actual
sample archive, reports, worker logs, environment, status and partial outputs.
Consult task status and aggregate state before treating an artifact as a
successful result.

### Required real-run evidence

Keep local real execution and cloud lifecycle outcomes separate from portable
subprocess-substitute tests. Record the manifest and wheel commit/provenance,
actual CPU/GPU and runtime versions, requested/resolved placement, per-task
outcomes, batch wall time and retrieved outputs. Include an independent failed
task followed by a completed task when validating failure continuation.

For cloud, retain pre-allocation balance/assignments, allocation outcome, actual
GPU and active rate, deployment/execution/download/release durations, final
balance and server session listing. Distinguish rounded account balance changes
from rate-times-wall estimates; missing usage is not zero cost. Charge failed
attempts against the total 10 CU envelope. Kernel or steady-run timing alone is
not full-lifecycle evidence for cloud placement.


## Heterogeneous benchmark interpretation

MC-COLAB-02 is a float64, long-only, fixed-weight, per-step rebalanced, zero-cost workload, not a trading execution benchmark. Formal path seeds are 104729, 130363, 155921, 181081, 205019; synthetic input seed 1729 is separate. CPU MT19937 and GPU XORWOW runs are unpaired experiments. Warm timing repeats are not independent seeds. Local evidence used i7-14700KF / RTX2070 8GB; actual cloud CU observations are needed for cloud cost claims. The historical unreceipted Xeon/L4 10M-path observation (186.592s/4.098s, CVaR .370436/.370437) is provenance, not formal equivalence evidence.

Run the migrated benchmark in a separate research environment with FactorLab-Research installed non-editably together with its pinned FactorLab dependency. The launcher and fixed configurations belong to FactorLab-Research, not this repository. Export the installed reliability configuration to a new file, then run the CPU pilot:

```sh
python -I -c "from importlib.resources import files; from pathlib import Path; Path('mc-colab-reliability.json').write_bytes(files('factorlab_research.monte_carlo').joinpath('resources/mc_colab_02_reliability.json').read_bytes())"
python -I -m factorlab_research.tools.research.run_mc_colab_benchmark run --config mc-colab-reliability.json --device cpu --first-seed-only --points-only --output <new-results>
```

Use `--device gpu` separately in a research environment with FactorLab's `monte-carlo-cuda` extra and a compatible CUDA runtime. Packaged profiles `mc_colab_02_reliability.json` and `mc_colab_02_scale.json` distinguish reliability and scaling. The first-seed pilot retains the selected profile's path count; it is not the 257-path installation smoke. Remove `--first-seed-only` for five independent seeds; remove `--points-only` for path-level uncertainty. Historical pilot, crossover, capacity and frozen Colab submission configurations belong to the private [heterogeneous benchmark archive](https://github.com/Wind-Maker1001/FactorLab-Research/tree/refactor/audit-r05b-complete-research-separation/reproduction/heterogeneous-mc-benchmark); frozen commands require their original checkout. Capacity runs are not five-seed reliability. Use the same tool's `compare` and `cost` commands with original study JSON identities. The fixed campaign report generator requires its archived original checkout.

Report cold imports/setup, warm simulation, reliability analysis and end-to-end time separately; synchronized profiling is not the steady-throughput denominator. Do not average batch VaR/CVaR. Disk-backed exact whole-sample statistics include I/O; do not silently subsample expensive uncertainty analysis. Report Wilson probability, binomial-order quantile and path-bootstrap CVaR intervals distinctly from across-seed variation. CPU/GPU Welch intervals are unpaired and family-adjusted; no supplied business-equivalence margin means no equivalence verdict. CU accounting needs balance before/after and the matching whole allocation interval including setup/idle as appropriate; missing CU is null, not zero. Hardware identity is actual allocation, not the requested tier. Do not convert local hardware into hypothetical Colab CU.


## Source and recovery

Source snapshot `433cd82`; original repository paths: `docs/research/colab.md`, `docs/research/mc-colab-02.md`, `docs/research/mc-colab-03.md`. Original study statuses describe their frozen evidence, not blanket restrictions on later studies. Recover original Markdown and locate original study payloads through [history recovery](../validation/history/README.md) and [INDEX.csv](../validation/history/P13-04-INDEX.csv), filtering by original path; Git originals remain available with `git show 433cd82:<original-path>`. New study outputs belong under `results/`.
