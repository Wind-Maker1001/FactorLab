"""Physical-source preservation and explicit-query boundaries."""
from dataclasses import replace
import io
import zipfile

import pandas as pd
import pytest

from factorlab.data.financial_assets import (
    LocalFinancialAssetsAdapter, NativePartition, NativeTable, PHYSICAL_KEYS,
    bounded_native_window,
)
from factorlab.data.hub.contracts import UnsupportedQueryError


def native_table(tmp_path):
    archive = tmp_path / "index.zip"
    frame = pd.DataFrame({
        "date": pd.to_datetime(["2025-01-02", "2025-01-03", "2025-01-03", "2025-01-03"]),
        "instrument": ["000905.SH", "000905.SH", "000905.SH", "000300.SH"],
        "member_code": ["600001.SH"] * 4,
        "weight": [0.1, 0.100005, 0.2, 0.3],
        "taxonomy": ["native"] * 4,
        "unrequested": [99] * 4,
    })
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("index/weights/2025-01-01_2025-01-31.parquet", frame.to_parquet(index=False))
        # An unrelated corrupt member must not be inspected.
        output.writestr("index/weights/2026-01-01_2026-01-31.parquet", b"not parquet")
    partition = NativePartition(archive, "index/weights/2025-01-01_2025-01-31.parquet",
                                "2025-01-01", "2025-01-31", "BQ/index.zip")
    return NativeTable("index_weights", "BQ", "weights", (partition,), "date", "instrument",
                       ("member_code", "weight"), identity_columns=("taxonomy",))


def test_projection_coordinates_and_conflicting_rows_are_preserved(tmp_path):
    table = native_table(tmp_path)
    from factorlab.data.hub import DataHub

    result = DataHub({"native": LocalFinancialAssetsAdapter([table])}).read(
        "native", "index_weights", symbol="000905.SH", start="2025-01-03", end="2025-01-03")
    assert result.data.source_row.tolist() == [1, 2]
    assert result.data.weight.tolist() == [0.100005, 0.2]
    assert result.data.taxonomy.tolist() == ["native", "native"]
    assert "unrequested" not in result.data
    assert result.metadata.identity_keys == PHYSICAL_KEYS
    assert not result.data.duplicated(list(PHYSICAL_KEYS)).any()
    assert result.data.duplicated(["date", "instrument", "member_code"]).sum() == 1
    assert result.metadata.provenance["known_at"] == "UNKNOWN"
    assert result.metadata.provenance["reads"][0]["physical_rows"] == 4


def test_native_queries_reject_inferred_pit_and_stable_identity(tmp_path):
    adapter = LocalFinancialAssetsAdapter([native_table(tmp_path)])
    query = dict(symbol="000905.SH", start="2025-01-03", end="2025-01-03")
    with pytest.raises(UnsupportedQueryError, match="known_at"):
        adapter.read("index_weights", **query, knowledge_as_of="2025-01-03")
    with pytest.raises(UnsupportedQueryError, match="security_id"):
        adapter.read("index_weights", **query, security_id="stable-id")
    with pytest.raises(UnsupportedQueryError, match="no catalog-bound"):
        adapter.read("index_weights", symbol="000905.SH", start="2024-01-01", end="2024-01-02")


def test_explicit_source_selection_and_partition_identity(tmp_path):
    table = native_table(tmp_path)
    with pytest.raises(ValueError, match="one explicit source"):
        LocalFinancialAssetsAdapter([table, table])
    with pytest.raises(ValueError, match="bound more than once"):
        bounded_native_window(replace(table, partitions=table.partitions * 2),
                              "2025-01-03", "2025-01-03", "000905.SH")


def test_financial_report_types_revisions_and_excel_rows(tmp_path):
    archive = tmp_path / "financial.zip"
    frame = pd.DataFrame({"report_date": ["2024-12-31"] * 3,
                          "code": ["000001"] * 3,
                          "report_type": ["consolidated", "parent", "consolidated"],
                          "revision": [1, 1, 2], "profit": [10, 8, 11]})
    stream = io.BytesIO()
    with pd.ExcelWriter(stream, engine="openpyxl") as writer:
        frame.to_excel(writer, sheet_name="Statements", index=False, startrow=2)
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("statement.xlsx", stream.getvalue())
    partition = NativePartition(archive, "statement.xlsx", "2024-12-31", "2024-12-31",
                                "CN/financial.zip", sheet="Statements", header=2)
    table = NativeTable("financial_statements", "CN", "statement", (partition,),
                        "report_date", "code", ("profit",),
                        identity_columns=("report_type", "revision"))
    from factorlab.data.hub import DataHub
    result = DataHub({'native': LocalFinancialAssetsAdapter([table])}).read(
        'native', 'financial_statements', symbol='000001', start='2024-12-31', end='2024-12-31')
    assert result.data.source_row.tolist() == [4, 5, 6]
    assert result.data.report_type.tolist() == ["consolidated", "parent", "consolidated"]
    assert result.data.revision.tolist() == [1, 1, 2]
    assert result.data.code.tolist() == ["000001"] * 3
    sliced = replace(table, partitions=(replace(partition, data_start_row=5, row_count=1),))
    sample = bounded_native_window(sliced, "2024-12-31", "2024-12-31", "000001")
    assert sample.data.source_row.tolist() == [5]
    assert sample.data.report_type.tolist() == ["parent"]


def test_composition_preserves_existing_adapter_contract():
    from factorlab.data.hub import DataHub
    from factorlab.data.hub.adapters import MembershipAdapter
    from factorlab.universe.csi500 import DataFramePointInTimeUniverse

    daily = pd.DataFrame({"date": pd.to_datetime(["2025-01-02", "2025-01-03"]),
                          "symbol": ["600001.SH", "600001.SH"]})
    delegate = MembershipAdapter(DataFramePointInTimeUniverse(daily), index_symbol="000905.SH")
    adapter = LocalFinancialAssetsAdapter(delegates={"membership": delegate})
    result = DataHub({"local": adapter}).read("local", "membership", symbol="000905.SH",
                                             start="2025-01-02", end="2025-01-03")
    expected = delegate.read("membership", symbol="000905.SH", security_id=None,
                             start="2025-01-02", end="2025-01-03", knowledge_as_of=None)
    pd.testing.assert_frame_equal(result.data, expected.data)
    assert result.metadata.source_id == "DataFramePointInTimeUniverse"
    assert adapter.capabilities == frozenset({"membership"})
