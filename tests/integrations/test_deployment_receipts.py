"""Lossless receipt storage and transaction-local immutable state blocks."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import json
import sqlite3
import zlib

import pytest

from factorlab.strategies.deployment_receipts import (
    FORMAT, create_state_blocks, decode_receipt, encode_receipt, receipt_node,
    validate_receipt_storage,
)
from factorlab.trading.storage import encode, dumps


@pytest.fixture
def db():
    connection = sqlite3.connect(":memory:")
    create_state_blocks(connection)
    yield connection
    connection.close()


@pytest.fixture
def receipt():
    return {
        "watermark": "bar:one",
        "decision": {"state": {
            "large": "repeated state " * 2000,
            "amount": Decimal("1.2300"),
            "time": datetime(2026, 1, 2, tzinfo=timezone.utc),
            "nested": {"json": json.dumps({"decimal": "not a typed value"}),
                       "values": [Decimal("0.001"), {"utc": "literal"}]},
        }},
    }


@pytest.mark.parametrize("legacy", [False, True])
def test_receipt_roundtrip_preserves_typed_values_and_json_strings(db, receipt, legacy):
    original = deepcopy(receipt)
    if legacy:
        text = dumps(receipt)
    else:
        with db:
            db.execute("BEGIN")
            text = encode_receipt(db, receipt)
        assert json.loads(text)["format"] == FORMAT
        assert json.loads(text)["references"]
    assert receipt == original
    assert receipt_node(db, text) == encode(original)
    restored = decode_receipt(db, text)
    assert restored == original
    assert type(restored["decision"]["state"]["amount"]) is Decimal
    assert restored["decision"]["state"]["amount"].as_tuple() == Decimal("1.2300").as_tuple()
    assert type(restored["decision"]["state"]["time"]) is datetime
    assert type(restored["decision"]["state"]["nested"]["json"]) is str


def test_identical_blocks_reused_across_fields_and_receipts(db, receipt):
    receipt["decision"]["state"]["same"] = receipt["decision"]["state"]["large"]
    with db:
        db.execute("BEGIN")
        first = encode_receipt(db, receipt)
        second = encode_receipt(db, dict(receipt, watermark="bar:two"))
    assert db.execute("SELECT count(*) FROM instance_state_blocks").fetchone()[0] == 1
    refs = json.loads(first)["references"]
    assert len(refs) == 2 and refs[0][1] == refs[1][1]
    assert decode_receipt(db, first) == receipt
    assert decode_receipt(db, second) == dict(receipt, watermark="bar:two")


@pytest.mark.parametrize("damage", ["missing", "identity", "compressed"])
def test_missing_or_corrupt_block_rejected(db, receipt, damage):
    with db:
        db.execute("BEGIN")
        text = encode_receipt(db, receipt)
    with db:
        if damage == "missing":
            db.execute("DELETE FROM instance_state_blocks")
        else:
            payload = zlib.compress(b"different content") if damage == "identity" else b"not zlib"
            db.execute("UPDATE instance_state_blocks SET payload=?", (payload,))
    if damage == "compressed":
        with pytest.raises(zlib.error):
            decode_receipt(db, text)
    else:
        match = "missing deployment state block" if damage == "missing" else "identity mismatch"
        with pytest.raises(ValueError, match=match):
            decode_receipt(db, text)


@pytest.mark.parametrize('damage', ['table', 'block', 'digest'])
def test_backup_validation_rejects_broken_block_storage(db, receipt, damage):
    db.execute('CREATE TABLE instance_decisions(result TEXT NOT NULL)')
    with db:
        db.execute('BEGIN')
        db.execute('INSERT INTO instance_decisions VALUES(?)', (encode_receipt(db, receipt),))
    validate_receipt_storage(db)
    with db:
        if damage == 'table':
            db.execute('DROP TABLE instance_state_blocks')
        elif damage == 'block':
            db.execute('DELETE FROM instance_state_blocks')
        else:
            db.execute('UPDATE instance_state_blocks SET payload=?', (zlib.compress(b'changed'),))
    with pytest.raises(ValueError, match='missing deployment state block|identity mismatch'):
        validate_receipt_storage(db)


def test_existing_digest_with_different_content_rejected(db, receipt):
    with db:
        db.execute("BEGIN")
        encode_receipt(db, receipt)
    with db:
        db.execute("UPDATE instance_state_blocks SET payload=?", (zlib.compress(b"collision"),))
    with pytest.raises(ValueError, match="content conflict"):
        with db:
            db.execute("BEGIN")
            encode_receipt(db, receipt)


def test_blocks_and_receipt_roll_back_together(db, receipt):
    db.execute("CREATE TABLE receipts (payload TEXT NOT NULL)")
    with pytest.raises(RuntimeError, match="abort"):
        with db:
            db.execute("BEGIN")
            text = encode_receipt(db, receipt)
            db.execute("INSERT INTO receipts VALUES (?)", (text,))
            assert db.execute("SELECT count(*) FROM instance_state_blocks").fetchone()[0] == 1
            raise RuntimeError("abort")
    assert db.execute("SELECT count(*) FROM receipts").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM instance_state_blocks").fetchone()[0] == 0
    with db:
        db.execute("BEGIN")
        text = encode_receipt(db, receipt)
    assert decode_receipt(db, text) == receipt


def test_encoding_outside_transaction_rejected_without_writes(db, receipt):
    assert not db.in_transaction
    with pytest.raises(RuntimeError, match="active transaction"):
        encode_receipt(db, receipt)
    assert not db.in_transaction
    assert db.execute("SELECT count(*) FROM instance_state_blocks").fetchone()[0] == 0
