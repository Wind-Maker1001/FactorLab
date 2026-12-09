# AUDIT-R03 — research identity, installation and security

The ten findings below follow the independently reviewed scope. Existing historical receipts and research qualifications are not rewritten. Current implementation and verification are recorded separately so a pending check is not reported as a pass.

| Finding | Required contract | State |
|---|---|---|
| AUD-D-001 | Native Runner execution reuse remains unprovable without worker evidence; expose gaps and preserve original UTF-8 bytes | Implemented; directed regressions and installed acceptance passed |
| AUD-D-002 | Declare entry-specific comparison support; reject unsupported or insufficient identities | Implemented; directed regressions and installed acceptance passed |
| AUD-D-003 | Preserve entry extras selection, including model benchmark without Monte Carlo extras | Implemented; directed regressions and installed acceptance passed |
| AUD-F-002 | Authenticated transports reject redirects without contacting destinations | Implemented; directed regressions and installed acceptance passed |
| AUD-F-003 | Local current-domain test selection includes trading, integrations, prediction and root tests; retain justified historical exclusions | Implemented; selection-contract regression passed |
| AUD-F-004 | Core help remains independent of research packages; documented research installs request their extras | Implemented; directed regressions and installed acceptance passed |
| AUD-F-006 | Encode SQLite file URIs, close scoped connections and initialize schema/version atomically | Implemented; directed regressions and installed acceptance passed |
| AUD-F-009 | Reject invalid credential encodings before persistence; sanitized DPAPI errors retain no plaintext document | Implemented; directed regressions and installed acceptance passed |
| AUD-F-011 | Current distribution and operation claims match shipped code; license review covers actual new artifacts | Corrected; artifact contents verified, captured-response permissions remain an explicit sdist release gate |
| AUD-F-012 | Quote remote shell values, isolate temporary files and explicitly apply tar data filtering | Implemented; directed regressions and installed acceptance passed |

## Implemented contracts

- D-001: Runner receipts declare strict execution reuse unsupported. Definition/config/study text preserves the original UTF-8 bytes, including CRLF. Catalog reuse reports every existing evidence gap even when a measured mismatch establishes `NOT_IDENTICAL`; absent worker identity or directory evidence still prevents proof. Historical `UNPROVABLE` and `NOT_IDENTICAL` records remain unchanged.
- D-002: The existing entry registry has an exhaustive comparison capability map. Only completed credit PD temporal-holdout and completed cross-strategy evaluations have conditional writer support. Other registered entries are unsupported for direct cross-run comparison; unknown entries produce a structured refusal. Generic Tracker records retain their existing identity contract.
- D-003: Worker extras no longer overwrite the model-benchmark empty-extra selection; other entry-specific selections remain intact.
- F-002: Market-data GET and authenticated webhook POST use their integrations' existing no-redirect handlers. Redirect responses remain rejected responses rather than success.
- F-003: Both local suites derive current domains from pytest configuration and expand root file patterns explicitly. Software acceptance retains the existing historical/control exclusions and synthetic reinclusions.
- F-004: Parser construction and help do not import the numerical research stack. Research installation instructions explicitly request the research extra.
- F-006: Read-only SQLite locators use encoded file URIs; scoped connections close on success and exceptions. Runtime schema/version and catalog schema/meta initialization are transactional.
- F-009: Credential encodings reject control characters before persistence and reject malformed delimiter blobs. DPAPI parse, shape and process failures expose a constant error without a chained plaintext JSON exception.
- F-011: Current documentation acknowledges shipped gateways and separates offline synthetic use from explicitly authorized network use. The [license addendum](LICENSE_SCOPE_ADDENDUM.md) preserves historical artifact scope and records current release gates.
- F-012: Snapshot shell values use shell quoting; remote intermediates occupy an exclusive temporary root. Explicit legacy SCP mode matches the quoted remote-path contract. Extraction uses the tar data filter in a fresh destination.

## Independent review

An independent high-effort review found an SCP protocol mismatch: default SFTP treats shell-quoted paths literally. Selecting legacy SCP explicitly fixes the mismatch. The reviewer independently confirmed the correction. Regression coverage checks the protocol and remote-path round trip, ordinary archive extraction, traversal, escaping links and special-file rejection.

## Recorded checks

- Integrated directed regressions: **279 passed, 1 deselected**. The selected files cover the modified credential, transport, SQLite, maintenance, catalog, batch, comparison, reuse, CLI and local-selection contracts.
- The separately exercised local-download recovery test reaches `MARKET DATA QUALIFICATION REQUIRED` after recovery because its fixture is schema-v1 diagnostic data. It is not counted as passing. Its deferred fixture update has a TODO at the expectation; the qualification gate is unchanged. A separate baseline archive attempt failed earlier on the required Git identity and is not evidence for the same failure.
- Final acceptance used the research wheel pinned to implementation commit `e05039128982a30eeee740a9dbcbd9453bc5d601`, CPython 3.14, and separate core/research virtual environments. Commands ran outside the source checkout with `-I` and wheel-installed modules.
- Core-only acceptance passed with NumPy, pandas, SciPy and PyYAML absent: root CLI help, cross-market help, Binance execution entry help and research-batch help. Both installed environments passed `pip check`.
- A real installed `model_benchmark` worker completed a synthetic factor-score task and produced all declared outputs while `ziglang`, `nvidia-ml-py` and `cupy-cuda13x` were absent. This verifies the repaired dependency selection beyond mocked metadata.
- The documented offline four-model demo completed from the installed research wheel. Its built-in network prohibition remained enabled and results retain `SYNTHETIC / SOFTWARE_ONLY / NOT FINANCIAL EVIDENCE`.
- Wheel and sdist builds completed. Their [actual member inventory](DISTRIBUTION-CONTENTS.json) verifies MIT metadata, LICENSE/NOTICE and the Qlib adaptation's MIT text, with no bundled native binaries or dependency wheels. Captured prediction fixtures occur in the sdist and retain the release gate described in the license addendum.

### Directed regression command

```bash
python -m pytest -q \
  tests/test_audit_r03_security_boundaries.py \
  tests/integrations/test_alpaca_market_data.py \
  tests/integrations/test_demo_cloud_monitor.py \
  tests/integrations/test_alpaca_cloud_runtime.py \
  tests/research/test_maintenance.py tests/research/test_research_catalog.py \
  tests/research/test_research_batch.py \
  tests/research/test_research_catalog_comparison.py \
  tests/research/test_research_catalog_reuse.py \
  tests/security/test_local_acceptance_selection.py \
  tests/research/test_cli_download_contract.py \
  --deselect=tests/research/test_cli_download_contract.py::test_public_local_file_failure_blocks_research_until_verified_recovery
```

## Verification boundary

Tests use synthetic inputs, fake credentials and offline transports or localhost only. Installation checks use fresh environments outside the checkout and wheel-installed code. No production endpoints, trading credentials, deployment changes or historical research reruns are involved.

The sdist omission claim was independently disproved; packaging scope and MANIFEST are unchanged. The work does not add worker provenance, a universal sample identity, a scheduler, Tracker or Catalog, migrate research assets, restore GitHub CI, or initiate another research phase.
