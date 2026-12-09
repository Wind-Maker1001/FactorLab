# AUDIT-R09 — research infrastructure and engineering

The implementation baseline is merged R03 (`0fbbd4e8d78c810c9cd4357ecaf0f60a86bd2857`). Historical receipts and qualifications are not rewritten.

| Finding | Disposition | Evidence |
|---|---|---|
| AUD-D-004 | Implemented method-specific admission; installed equal/default methods passed | [D004/D011](D004-D011.md) |
| AUD-D-006 | Implemented bounded aggregate summaries with separate full-detail receipts | [D006](D006.md) |
| AUD-D-011 | Implemented identity/frequency fixes and clarified existing Console scope | [D004/D011](D004-D011.md) |
| AUD-F-005 | Implemented MCP presentation redaction; focused regression passed | [Presentation](PRESENTATION.md) |
| AUD-F-007 | Clarified contracts; actual offline resolver, pip check and installed methods passed | [Environments](ENVIRONMENTS.md) |
| AUD-F-008 | Single-writer contract clarification; versioned bundle publication already isolated | [Model publication](MODEL_PUBLICATION.md) |
| AUD-F-013 | Implemented public quality-report projection; focused regression passed | [Presentation](PRESENTATION.md) |

Independent review identified and resolved worker input-binding shadowing and aggregate-summary omissions (diagnostics, evidence restrictions and confidence intervals). The initially missing presentation/environment evidence documents are included. Targeted follow-up regressions and source-external installation results are recorded in the linked evidence.

Strict execution reuse remains unsupported without worker evidence. Comparison admission remains entry-specific. Missing-dependency `DATA_LIMITED`, historical `UNPROVABLE` and `OUTPUT_EXCEEDS_VERIFICATION_BUDGET` outcomes retain their meaning. No universal sample identity or worker provenance is added.

The prediction-response redistribution permission gate remains unresolved. Local wheel installation checks do not authorize an sdist, PyPI release or publication of research assets. No deployment, repository migration, CI restoration or new research phase is included.
