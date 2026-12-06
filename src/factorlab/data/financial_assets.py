"""Catalog-bound native financial observations and existing domain adapters.

Native dates select observed records, not historical knowledge. Bind one explicit
source/table per capability; selecting a taxonomy or financial report variant is
an explicit caller decision, never a last-row or source-priority rule.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import io
from pathlib import Path
from typing import Mapping
import zipfile

import pandas as pd

from factorlab.data.hub.contracts import QueryResult, SourceMetadata, UnsupportedQueryError


PHYSICAL_KEYS = ("source_id", "source_table", "source_member", "source_row")
NATIVE_KINDS = frozenset({"membership", "index_weights", "industries",
                          "security_status", "financial_statements"})


@dataclass(frozen=True)
class NativePartition:
    """Exact catalog member and inclusive observed-date bounds.

    ``header`` is the zero-based Excel header row. Source Excel row numbers are
    one-based worksheet coordinates; Parquet row numbers are zero-based.
    ``archive_id`` distinguishes source archives without publishing local paths.
    """

    archive: Path
    member: str
    start: str
    end: str
    archive_id: str
    sheet: str | None = None
    header: int = 0
    data_start_row: int | None = None
    row_count: int | None = None


@dataclass(frozen=True)
class NativeTable:
    """A source-isolated projection, explicitly including all identity variants.

    ``identity_columns`` names native taxonomy/report-type/revision fields that
    must survive projection. Native identifiers are not stable security IDs.
    Source-version values are inherited declarations, not freshly verified hashes.
    """

    kind: str
    source_id: str
    table: str
    partitions: tuple[NativePartition, ...]
    date_column: str
    symbol_column: str
    columns: tuple[str, ...]
    identity_columns: tuple[str, ...] = ()
    string_columns: tuple[str, ...] = ()
    source_version: str | None = None
    acquired_at: str | None = None
    rights: str = "UNKNOWN"
    time_fields: Mapping[str, str] = field(default_factory=dict)
    field_semantics: Mapping[str, Mapping] = field(default_factory=dict)


def bounded_native_window(table: NativeTable, start: str, end: str,
                          symbol: str) -> QueryResult:
    """Read only explicitly bound overlapping members and projected columns.

    ZIP Parquet members must be decompressed before projection. Excel parsing
    uses the selected worksheet/columns, not other sheets or archive members.
    No archive enumeration, extraction, hashing, filling, or source rewriting.
    """
    if table.kind not in NATIVE_KINDS:
        raise UnsupportedQueryError(f"unsupported native kind: {table.kind}")
    columns = tuple(dict.fromkeys((table.date_column, table.symbol_column,
                                  *table.identity_columns, *table.columns)))
    if set(columns).intersection(PHYSICAL_KEYS):
        raise ValueError("native columns collide with physical provenance columns")
    selected = tuple(p for p in table.partitions if p.start <= end and p.end >= start)
    if not selected:
        raise UnsupportedQueryError("no catalog-bound partition overlaps requested window")
    coordinates = [(p.archive_id, p.member, p.sheet) for p in selected]
    if len(set(coordinates)) != len(coordinates):
        raise ValueError("a physical partition is bound more than once")
    frames, reads = [], []
    for partition in selected:
        with zipfile.ZipFile(partition.archive) as archive:
            content = io.BytesIO(archive.read(partition.member))
        suffix = Path(partition.member).suffix.lower()
        if suffix == ".parquet":
            frame = pd.read_parquet(content, columns=list(columns))
            first_row = 0
        elif suffix in {".xlsx", ".xls"}:
            if partition.sheet is None:
                raise ValueError("Excel partitions require an explicit worksheet")
            first_row = (partition.data_start_row if partition.data_start_row is not None
                         else partition.header + 2)
            frame = pd.read_excel(content, sheet_name=partition.sheet,
                                  header=partition.header, usecols=list(columns),
                                  skiprows=range(partition.header + 1, first_row - 1),
                                  nrows=partition.row_count,
                                  dtype={column: str for column in
                                         (table.symbol_column, *table.string_columns)})
        else:
            raise UnsupportedQueryError(f"unsupported native member type: {suffix}")
        frame = frame.copy()
        frame["source_id"] = table.source_id
        frame["source_table"] = table.table
        # Archive aliases and worksheet names are part of physical identity.
        frame["source_member"] = (partition.archive_id + ":" + partition.member
                                  + (":" + partition.sheet if partition.sheet is not None else ""))
        frame["source_row"] = range(first_row, first_row + len(frame))
        dates = pd.to_datetime(frame[table.date_column], errors="raise")
        mask = dates.between(pd.Timestamp(start), pd.Timestamp(end)) & frame[
            table.symbol_column].eq(symbol)
        scoped = frame.loc[mask]
        frames.append(scoped)
        reads.append({"archive_id": partition.archive_id, "member": partition.member,
                      "sheet": partition.sheet, "physical_rows": len(frame),
                      "first_source_row": first_row, "row_limit": partition.row_count,
                      "selected_rows": len(scoped), "columns": list(columns)})
    data = pd.concat(frames, ignore_index=True)
    metadata = SourceMetadata(
        source_id=table.source_id, data_version=table.source_version,
        acquired_at=table.acquired_at,
        identity_keys=PHYSICAL_KEYS,
        field_semantics=table.field_semantics,
        coverage="CATALOG_BOUND_OBSERVATIONS_ONLY; NO_FILL; CONFLICTS_RETAINED",
        time_fields={"effective": table.date_column, "provider_available": "UNKNOWN",
                     "announcement": "UNKNOWN", **table.time_fields},
        provenance={"table": table.table, "reads": reads,
                    "identity_columns": list(table.identity_columns),
                    "rights": table.rights, "known_at": "UNKNOWN",
                    "source_version_status": "INHERITED_DECLARATION_NOT_REHASHED",
                    "symbol_column": table.symbol_column,
                    "symbol_semantics": "NATIVE_SOURCE_IDENTIFIER; NOT_STABLE_SECURITY_ID",
                    "weight_units": "UNKNOWN; VALUES_NOT_RESCALED",
                    "revision_policy": "ALL_PHYSICAL_ROWS_RETAINED; NO_LAST_ROW_SELECTION"},
    )
    return QueryResult(data, metadata)


class LocalFinancialAssetsAdapter:
    """Compose existing adapters with explicitly selected native local tables.

    Supply MembershipAdapter, SecurityDataAdapter or CorporateActionAdapter in
    ``delegates`` for their existing contracts. Each key delegates exactly that
    capability; native tables supply only additional/unverified source domains.
    Native symbol queries use the bound symbol column (index for weights and
    membership, security for statements/status, as defined by the source table).
    """

    def __init__(self, tables=(), *, delegates=None):
        self._tables = {}
        self._delegates = dict(delegates or {})
        for table in tables:
            if table.kind not in NATIVE_KINDS:
                raise ValueError(f"unsupported native kind: {table.kind}")
            if table.kind in self._tables or table.kind in self._delegates:
                raise ValueError(f"select one explicit source for {table.kind}")
            self._tables[table.kind] = table
        for kind, adapter in self._delegates.items():
            if kind not in adapter.capabilities:
                raise ValueError(f"delegate does not support {kind}")
        self.capabilities = frozenset(self._tables.keys() | self._delegates.keys())
        self.native_symbol_kinds = frozenset(self._tables)

    def read(self, kind, *, symbol=None, security_id=None, start, end,
             knowledge_as_of=None):
        if kind in self._delegates:
            return self._delegates[kind].read(
                kind, symbol=symbol, security_id=security_id, start=start,
                end=end, knowledge_as_of=knowledge_as_of)
        if kind not in self._tables:
            raise UnsupportedQueryError(f"unbound local financial capability: {kind}")
        if knowledge_as_of is not None:
            raise UnsupportedQueryError("native historical known_at UNKNOWN; knowledge_as_of unsupported")
        if security_id is not None:
            raise UnsupportedQueryError("native source identifiers have no stable security_id mapping")
        if symbol is None:
            raise UnsupportedQueryError("native reads require an explicit source symbol")
        return bounded_native_window(self._tables[kind], start, end, symbol)
