"""Single-operation integrity ownership and independent subsequent reads."""

from collections import Counter
import hashlib
import json
import os
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from factorlab.engineering.yhh30m import IntradayDataError, IntradayParquetProvider
from factorlab.engineering.yhh30m import validation
from factorlab.engineering.yhh30m.contract import json_bytes
from factorlab.engineering.yhh30m.conversion import convert
from factorlab.engineering.yhh30m.storage import verify_partition
from tests.minute_data.test_yhh30m import fixture_bundle


@pytest.fixture
def published(tmp_path):
    source, audit = fixture_bundle(tmp_path)
    root = tmp_path / "published"
    convert(source, audit, root)
    return root


def test_full_verify_hashes_and_opens_each_artifact_once(published, monkeypatch):
    opens, hashes, readers = Counter(), Counter(), []
    original_open, original_digest = Path.open, hashlib.file_digest
    original_parquet = pq.ParquetFile

    def open_file(path, *args, **kwargs):
        if path.name in {"receipt.json", "bars.parquet"}:
            opens[path] += 1
        return original_open(path, *args, **kwargs)

    def digest(handle, *args, **kwargs):
        hashes[Path(handle.name)] += 1
        return original_digest(handle, *args, **kwargs)

    def parquet(*args, **kwargs):
        reader = original_parquet(*args, **kwargs)
        readers.append(reader)
        return reader

    provider = IntradayParquetProvider(published, purpose="engineering")
    monkeypatch.setattr(Path, "open", open_file)
    monkeypatch.setattr(hashlib, "file_digest", digest)
    monkeypatch.setattr(pq, "ParquetFile", parquet)
    assert provider.verify()["status"] == "VERIFIED"
    assert len(readers) == len(provider.catalog["partitions"]) == 2
    assert all(reader.closed for reader in readers)
    assert len(opens) == 4 and set(opens.values()) == {1}
    assert len(hashes) == 2 and set(hashes.values()) == {1}


@pytest.mark.parametrize("operation", ["verify", "read"])
@pytest.mark.parametrize("replacement", [False, True])
def test_new_operation_rechecks_changed_content(published, operation, replacement):
    provider = IntradayParquetProvider(published, purpose="engineering")
    consume = provider.verify if operation == "verify" else lambda: list(provider.iter_batches())
    consume()
    path = published / provider.catalog["partitions"][0]["parquet"]
    content = bytearray(path.read_bytes())
    content[len(content) // 2] ^= 1
    if replacement:
        new = path.with_suffix(".replacement")
        new.write_bytes(content)
        new.replace(path)
    else:
        path.write_bytes(content)
    with pytest.raises(IntradayDataError, match="INTRADAY_ARTIFACT_HASH_MISMATCH"):
        consume()


def test_versions_do_not_share_verified_results(published, tmp_path):
    import shutil
    other = tmp_path / "other-version"
    shutil.copytree(published, other)
    first = IntradayParquetProvider(published, purpose="engineering")
    second = IntradayParquetProvider(other, purpose="engineering")
    first.verify()
    (other / second.catalog["partitions"][0]["parquet"]).write_bytes(b"changed-version")
    with pytest.raises(IntradayDataError, match="INTRADAY_ARTIFACT_HASH_MISMATCH"):
        second.verify()
    assert first.verify()["status"] == "VERIFIED"


@pytest.mark.parametrize("operation", ["verify", "read", "standalone"])
def test_hash_and_decode_use_same_open_file(published, monkeypatch, operation):
    provider = IntradayParquetProvider(published, purpose="engineering")
    path = published / provider.catalog["partitions"][0]["parquet"]
    original = hashlib.file_digest
    replaced = []

    def digest(handle, *args, **kwargs):
        result = original(handle, *args, **kwargs)
        if Path(handle.name) == path and not replaced:
            replacement = path.with_suffix(".replacement")
            replacement.write_bytes(b"not parquet")
            if os.name == "nt":
                with pytest.raises(PermissionError):
                    replacement.replace(path)
            else:
                replacement.replace(path)
            replaced.append(True)
        return result

    monkeypatch.setattr(hashlib, "file_digest", digest)
    if operation == "verify":
        assert provider.verify()["rows"] == 6
    elif operation == "standalone":
        assert verify_partition(path.parent)["rows"] == 4
    else:
        assert sum(len(batch) for batch in provider.iter_batches()) == 6
    assert replaced
    if os.name == "nt":
        path.with_suffix(".replacement").replace(path)
    with pytest.raises(IntradayDataError, match="HASH_MISMATCH"):
        if operation == "standalone":
            verify_partition(path.parent)
        else:
            provider.verify()


def test_logical_replay_still_rejects_rehashed_wrong_values(published):
    catalog_path = published / "dataset.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    part = catalog["partitions"][0]
    path = published / part["parquet"]
    with pq.ParquetFile(path) as parquet:
        table = parquet.read()
    index = table.schema.get_field_index("close")
    table = table.set_column(index, table.schema.field(index), pa.array([99.] * len(table)))
    pq.write_table(table, path)
    receipt_path = published / part["receipt"]
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    part["parquet_sha256"] = receipt["parquet_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    part["parquet_bytes"] = receipt["parquet_bytes"] = path.stat().st_size
    receipt_path.write_bytes(json_bytes(receipt))
    part["receipt_sha256"] = hashlib.sha256(receipt_path.read_bytes()).hexdigest()
    catalog_path.write_bytes(json_bytes(catalog))
    with pytest.raises(IntradayDataError, match="SOURCE_SAMPLE_ROUNDTRIP_MISMATCH"):
        IntradayParquetProvider(published, purpose="engineering").verify()


@pytest.mark.parametrize("operation", ["standalone", "resume"])
def test_byte_identical_external_parquet_link_rejected(tmp_path, operation):
    from factorlab.forward.integrity import ForwardIntegrityError

    source, audit = fixture_bundle(tmp_path)
    root = tmp_path / "published"
    convert(source, audit, root)
    catalog = json.loads((root / "dataset.json").read_text(encoding="utf-8"))
    path = root / catalog["partitions"][0]["parquet"]
    external = tmp_path / "external.parquet"
    path.replace(external)
    path.symlink_to(external)
    assert path.read_bytes() == external.read_bytes()
    with pytest.raises(ForwardIntegrityError, match="symlink or reparse point"):
        if operation == "standalone":
            verify_partition(path.parent)
        else:
            convert(source, audit, root)


def test_iterator_close_releases_partition_reader(published, monkeypatch):
    original = validation.pq.ParquetFile
    readers = []

    def parquet(*args, **kwargs):
        reader = original(*args, **kwargs)
        readers.append(reader)
        return reader

    monkeypatch.setattr(validation.pq, "ParquetFile", parquet)
    iterator = IntradayParquetProvider(published, purpose="engineering").iter_batches(batch_size=1)
    next(iterator)
    assert len(readers) == 1 and not readers[0].closed
    iterator.close()
    assert readers[0].closed
