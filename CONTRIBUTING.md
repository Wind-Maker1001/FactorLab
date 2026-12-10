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
