# Local financial observations

`factorlab.data.financial_assets.LocalFinancialAssetsAdapter` combines existing
`MembershipAdapter`, `SecurityDataAdapter`, and `CorporateActionAdapter` instances
through an explicit capability-to-adapter mapping. Their original payload,
version, coverage, and knowledge-time rules remain in force. Native tables add
`index_weights`, `industries`, and `financial_statements`; native `membership`
and `security_status` bindings are also possible when only unverified vendor
observations exist. A capability has one explicitly selected source, not a
priority list.

## Actual bounded evidence

[local-native-samples.json](local-native-samples.json) records two actual reads
from the existing CSMAR catalog, with an explicit migrated raw-root override.
The catalog's archive/member identity and previously recorded SHA declarations
are retained; no source was hashed, copied, extracted to disk, or downloaded.
Only the first five data rows and selected columns were parsed in each member.
ZIP-contained workbook bytes must still be decompressed to access the workbook;
this is not a claim of five-row physical compressed I/O.

- `FS_Comins.xlsx`, `sheet1`, worksheet rows 4–8: five `000001` observations,
  accounting periods 1991-12-31 through 1994-06-30. The native report-type
  `Typrep`, correction flag `IfCorrect`, and correction-disclosure date
  `DeclareDate` survive projection. Native labels identify the two sampled
  revenue fields as yuan. **DeclareDate is a correction disclosure date, not a
  general financial-statement announcement or first-vendor-availability date.**
- `IDX_Smprat1.xlsx`, `sheet1`, rows 4–8: five component-weight observations for
  index `000906`, date 2022-10-25. Native `Stkcd` remains zero-padded text.
  The worksheet labels `Weight` as percent; values are not rescaled. This is
  neither a CSI500 sample nor a complete index-weight snapshot.

Both exports place field descriptions and units below the header. Explicit
`data_start_row=4` excludes those two metadata rows without treating them as
malformed financial observations. The workbook dimension declaration reports
one column despite wider physical rows; the existing pandas Excel reader handles
this source characteristic. No repair is written to source files.

The catalog filenames restrict use to the licensed institution. Evidence carries
`LICENSED_INSTITUTION_SCOPE; REDISTRIBUTION_NOT_ESTABLISHED`; the existence of a
readable workbook does not establish redistribution rights. Historical
`known_at`, supplier vintage, and acquisition timestamps remain UNKNOWN.

## Binding and queries

Bind exact catalog members with `NativePartition`, including archive alias,
observed-date bounds, and explicit worksheet for Excel. For bounded Excel
samples, `row_count` limits parsed records and `data_start_row` gives the
one-based first worksheet data row. A bound row slice is not complete coverage
of its date interval. `NativeTable` specifies the source date and symbol columns,
projection, and identity variants. Include taxonomy, report-type, correction,
and revision fields in `identity_columns`; use `string_columns` for additional
native code columns whose leading zeroes must survive Excel inference.

`DataHub({'local': adapter}).read('local', 'financial_statements',
symbol='000001', start='1991-12-31', end='1994-06-30')` returns native columns
plus `source_id`, `source_table`, `source_member`, and `source_row`. These four
physical coordinates form the declared `identity_keys`. Parquet rows are
zero-based; Excel rows are one-based worksheet coordinates. Archive alias and
worksheet are included in member identity. Native rows with the same economic
key remain separate, including conflicting report variants or revisions. No
sum-to-one weight normalization, deduplication, forward fill, report consolidation,
or taxonomy selection occurs.

For native tables, `symbol` means the explicitly bound native column: typically
an index code for membership/weights and a security code for statements/status.
Native reads reject `security_id` because a code is not a stable security ID.
They reject `knowledge_as_of` because observed history does not establish
historical knowledge. Delegated adapters retain their existing security and
knowledge-time support.

The native reader extends the existing bounded BQ audit-reader approach
(`tools/research/audit_structured_risk_data.py::table_window`) with explicit
catalog membership, projected columns, and pre-filter physical coordinates.
It does not re-enumerate all ZIP members to discover a dataset. BQ monthly
members must be supplied from the existing index/catalog. The existing audit
reader and market candidate reader retain their own contracts.

## P20-04 reassessment

Existing BQ evidence describes 18 observed CSI500 dates and 9,000 weight rows,
with an approximately 1.00005 sum and unestablished native units. Those are
inherited results, not new reads or permission to normalize. The old BQ root
was absent at its registered location during this investigation; its relocation
was not inferred from unrelated files. The old CSMAR root was also absent, but
an explicitly supplied migrated root resolved the catalog-bound statement and
weight members. The existing inventory and CSMAR catalog were actually read.

DQ-C01's 146 assets and 3,550 partitions describe registered scope, including
conflict/quarantine outcomes. They are not an admission certificate, nor a
reason to merge overlapping native exports. The old CSMAR catalog identifies
income statements but does not establish financial statement coverage, a
validated complete revision chain, or a profile for the sampled table. CNRDS
FRDT's previously reported 269,999 rows and 108 missing `ActlDt` remain inherited
evidence; even nonmissing `ActlDt` does not establish vendor historical
availability. Its old raw root was absent; it was not rescanned elsewhere.

The new reads remove the narrow question of whether the relocated income
statement and weight members are readable and can retain their native variants.
They do not remove P20-04's blockers: complete official historical index weights,
PIT industry classifications/status, stable security identity, known-at/revision
history, corporate-action-complete returns, historical execution restrictions,
and actual account holdings/cost evidence. No SEC raw/config pointer appears
in the inspected inventory section or matching indexed member records.
