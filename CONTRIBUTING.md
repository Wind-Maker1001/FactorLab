# Contributing

## Repository ownership

Research starts in FactorLab-Research and does not modify FactorLab by default.
Research source, project configuration, experiment results, project-specific tests
and historical reproduction materials belong in that repository. FactorLab must
not depend on a specific historical research project.

Extract only the minimum general capability required by an explicit public
consumer or a concrete capability gap. Deploy research outcomes through existing
strategy interfaces without the full experiment environment. Public regression
tests use independent synthetic fixtures, not historical configurations or results.
Keep implementation goal-driven and minimally sufficient; these boundaries do not
introduce approval processes, CI gates or management frameworks. See AGENTS.md.

## Execution design conditions

Production execution must fit Azure Standard B2ats v2 (2 vCPU, 1 GiB RAM), with
Binance, Alpaca and shared management components running continuously together;
the shortest strategy period is one minute. Account for these constraints when
designing resource ownership, dependencies, steady-state work and recovery paths.
Actual Azure deployment capacity remains uncertified; process concurrency limits
and local constrained measurements are not whole-host capacity acceptance.
The [execution guide](docs/execution-lightweight-install.md) owns installation
and resource details.

Existing Demo simulated-trading continuous authorization and its account, budget
and risk boundaries remain in force. Do not introduce a new authorization process
or infer permission to reset ledgers, clear UNKNOWN or override STOP/HALTED/PAUSED.

## Development and validation

Use Python 3.14, an isolated environment, and the pinned runtime/dev requirements.
Use necessary local regression, code review and actual integration acceptance.
Inspect numerical comparisons, distribution contents and safety refusals as relevant.
GitHub automatic CI and mandatory CI status checks are retired. Record unavailable history as BLOCKED
or NOT_RUN. Preserve old Golden, anchors and issued receipts. Never rehash an old
financial claim to approve a new implementation. No live accounts or orders.

Keep candidate factors separate from the existing fourteen-factor contract.
Document units, calendars, missingness, train/validation/test isolation and
execution approximations. Include a reproducible synthetic counterexample for
material behavior changes. Review public artifacts for paths, credentials and
restricted vendor-derived content before distribution.

## Documentation and historical evidence

Start from [docs/README.md](docs/README.md), retain one authoritative explanation
per interface, and link rather than copy it. Distinguish current commands from
historical reproduction commands and retired operations. Specific models,
parameters and study results belong in Research; remaining coupled material is
listed in the [repository boundary](docs/research/repository-boundary.md).

Keep historical failures, negative results and original receipt identities.
Large raw results, complete test logs, trade records and intermediate outputs
belong in existing result storage, not public docs by default. Before moving an
asset, close direct and dynamic consumers and preserve an indexed recovery source;
text-search absence alone is insufficient. Reuse the
[historical archive mechanism](docs/validation/history/README.md), including its
source commit, original paths and use restrictions. Do not rewrite frozen evidence
or Git history, upload restricted data, or treat the number of reports as maturity.
