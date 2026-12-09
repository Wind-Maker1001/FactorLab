# Current wheel/sdist license scope addendum

This addendum addresses AUD-F-011 for the current FactorLab wheel and source
distribution only. `LICENSE_FINAL_AUDIT.md`, `DEPENDENCY_LICENSE_REPORT.md`,
`RELEASE_LICENSE_DECISION.md` and their receipts retain their historical scope
and conclusions. Their artifact hashes do not approve later bytes.

## Source observations

The root MIT license and UFund-Me notice remain applicable as recorded in
`LICENSE` and `NOTICE`. Qlib-derived Alpha158/Alpha360 formulas are expressly
identified in `NOTICE`; `src/factorlab/factors/standard/__init__.py` contains the
Microsoft copyright and complete MIT permission and warranty text. Adapted
formulas are not the same claim as bundling the Qlib runtime. The historical
zero-embedded-source count must not be generalized to these later adaptations.

Fixture provenance is not uniformly synthetic. The adjustment/factor Golden
manifests describe retained regression inputs; the prior audit's Parquet/CSV
observations apply only to its recorded members. `tests/fixtures/p4_d01/README.md`
identifies frozen repository inputs and their original receipt, and
`tests/fixtures/p8_r11/README.md` identifies historical publication snapshots and
reduced CSVs. Neither is a fresh research authorization. In particular,
`tests/prediction/fixtures/manifest.json` identifies original Polymarket/Kalshi
API response objects and complete response bytes. Endpoint provenance and public
access alone do not establish redistribution permission for these real responses.

TODO: Before releasing a new sdist containing those API fixtures, establish and
record the applicable provider content terms/permission for the actual members,
or replace them with independently generated synthetic fixtures while preserving
the intended regression contract. Do not relabel captured responses synthetic.

## Packaging rules and artifact review

`pyproject.toml` declares MIT and `license-files = ["LICENSE", "NOTICE"]`.
Package discovery covers `factorlab*`; package-data rules also select console
assets, resources and native source files. `MANIFEST.in` selects test Python,
YAML, JSON, Parquet, CSV, Markdown and text files, plus the P8-R11 compressed JSON
fixtures. These are content rules, not a provenance or license approval: fixture
snapshots, copied notices and bundled native *source* need member-level review.
The current source tree includes gateways and network integration, unlike the
historical narrow research-only release description.

The scope assumes separately installed dependencies. It does not authorize
bundling dependency source, shared libraries, CUDA runtimes, compiler/toolchain
payloads or external readers. Optional dependency declarations are not evidence
that those components are present in either artifact. If build outputs include
such components, their actual contents and redistribution obligations require a
separate review rather than this addendum's scope.

## Verified local build scope

The implementation subject is commit `e05039128982a30eeee740a9dbcbd9453bc5d601`.
The commit-pinned research wheel has 867 members; the source distribution has
2,275 members. [DISTRIBUTION-CONTENTS.json](DISTRIBUTION-CONTENTS.json) records the
actual license members and captured prediction fixtures. Both artifacts retain
LICENSE, NOTICE and the Qlib adaptation's complete MIT text; METADATA and PKG-INFO
declare `License-Expression: MIT`. Neither inventory contains dependency wheels,
shared-library/extension binaries, executables or bundled compiler payloads.
Optional external dependencies remain separately installed requirements, not
redistributed code in these artifacts.

The sdist contains 105 JSON/CSV/Parquet/compressed-JSON test fixtures, including
six members under `tests/prediction/fixtures/`. The captured API response terms
remain unresolved as stated above. Therefore this review supports the corrected
source and wheel scope but **does not authorize publishing that sdist**. Resolving
those provider permissions is a release gate, not a reason to alter historical
fixtures or expand packaging in this repair. No new GitHub Release or PyPI
artifact is issued by this change. Historical license receipts remain unchanged.
