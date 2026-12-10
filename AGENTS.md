# Engineering principles

Work toward the stated goal with the minimum sufficient implementation. Reuse existing machinery; do not add approval processes, CI gates or management frameworks for repository ownership.

1. Research belongs in FactorLab-Research by default. A new research task does not modify FactorLab by default. Research source, project-specific configuration, experiment results, project-specific tests and historical reproduction materials belong in the research repository.
2. FactorLab must not depend on any specific historical research project. The dependency direction is FactorLab-Research → FactorLab.
3. Extract a general capability into FactorLab only when an explicit public consumer or a concrete capability gap requires it. Extract the minimum necessary capability, not an entire experiment.
4. Deploy research outcomes through the existing strategy interfaces, without carrying the full experimental environment into deployment.
5. Public regression tests use independent synthetic fixtures, not historical experiment configurations or results.

See CONTRIBUTING.md for development and validation conventions.
