# Engineering principles

Work toward the stated goal with the minimum sufficient implementation. Reuse existing machinery; do not add approval processes, CI gates or management frameworks for repository ownership.

1. Research belongs in FactorLab-Research by default. A new research task does not modify FactorLab by default. Research source, project-specific configuration, experiment results, project-specific tests and historical reproduction materials belong in the research repository.
2. FactorLab must not depend on any specific historical research project. The dependency direction is FactorLab-Research → FactorLab.
3. Extract a general capability into FactorLab only when an explicit public consumer or a concrete capability gap requires it. Extract the minimum necessary capability, not an entire experiment.
4. Deploy research outcomes through the existing strategy interfaces, without carrying the full experimental environment into deployment.
5. Public regression tests use independent synthetic fixtures, not historical experiment configurations or results.

## Execution and validation boundaries

Design for Azure Standard B2ats v2: 2 vCPU and 1 GiB RAM, with Binance, Alpaca and shared management components running continuously together and a shortest strategy period of one minute. Treat these limits as architectural inputs, not a final acceptance-only check. Actual Azure capacity is not yet certified; local constrained measurements do not certify cold start, rebuild or restart capacity.

Existing Demo simulated-trading continuous authorization remains effective within its established account, budget and risk boundaries. Documentation, installation and upgrades do not grant new authorization or permit live-money trading. Preserve STOP/HALTED/PAUSED, UNKNOWN protection, account ownership and surviving ledgers.

Automatic CI and mandatory CI status checks are retired. Use necessary local and targeted integration validation; do not restore CI or add approval machinery.

## Documentation and evidence

Use docs/README.md as the primary navigation. Current documentation serves installation, use, development and operations. Preserve historical identities, failures, negative results and limitations through indexed archives or explicit source commits; report count is not a maturity metric. New research results belong in Research or existing research storage. Large raw results, full test logs, trade trajectories and intermediate outputs do not enter public docs by default. Keep required consumer inputs and license/security attribution in place.

See CONTRIBUTING.md for development and validation conventions.
