import ast
from decimal import Decimal
import hashlib
import json
import re
import struct
import numpy as np
import pandas as pd
from factorlab.data.supplier_probe import response_rows

FIELDS = ("open", "high", "low", "close")


DECODER_SHA = "e28fae76760b1247a960cab285aa357c2d263b3212e7cabfb3f1ebfcc127d6ba"


GBBQ_DTYPE = np.dtype([("market", "u1"), ("code", "S7"), ("date", "<u4"),
                       ("category", "u1"), ("c1", "<f4"), ("c2", "<f4"),
                       ("c3", "<f4"), ("c4", "<f4")])


def digest(content):
    return hashlib.sha256(content).hexdigest()


def candidate_gbbq(content, decoder_source):
    """Vectorized candidate deciphering, with a pinned external key-table source.

    Only literal key bytes are read from the AST. External Python is NOT executed.
    This follows the pinned pytdx reader's block layout, not a supplier contract.
    No category is mapped to an authenticated action or share-capital definition.
    """
    if digest(decoder_source) != DECODER_SHA:
        raise ValueError("unpinned decoder reference")
    if len(content) < 4:
        raise ValueError("missing GBBQ count")
    count = struct.unpack_from("<I", content)[0]
    if len(content) != 4 + count * 29:
        raise ValueError("GBBQ count/length mismatch")
    tree = ast.parse(decoder_source)
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "GbbqReader")
    assignment = next(node for node in cls.body if isinstance(node, ast.Assign)
                      and any(isinstance(t, ast.Name) and t.id == "hexdump_keys" for t in node.targets))
    keys = np.frombuffer(bytes.fromhex(ast.literal_eval(assignment.value)), dtype="<u4")
    if len(keys) != 1044:
        raise ValueError("unexpected expanded key table")
    encrypted = np.frombuffer(content, dtype="u1", offset=4).reshape(count, 29)
    blocks = encrypted[:, :24].copy().reshape(-1, 8).view("<u4").reshape(-1, 2)
    left, right = blocks[:, 0] ^ keys[17], blocks[:, 1].copy()
    for position in range(16, 0, -1):
        value = keys[274 + ((left >> 16) & 255)] + keys[18 + (left >> 24)]
        value ^= keys[530 + ((left >> 8) & 255)]
        value += keys[786 + (left & 255)]
        left, right = right ^ value ^ keys[position], left
    decoded = np.column_stack((right ^ keys[0], left)).astype("<u4").view("u1").reshape(count, 24)
    clear = np.column_stack((decoded, encrypted[:, 24:])).astype("u1").tobytes()
    return np.frombuffer(clear, dtype=GBBQ_DTYPE).copy()


def exact_ohlc(integers, reference, divisor=100):
    """Existing fixed candidate scale only; no fitted scale or tolerance."""
    if divisor != 100:
        raise ValueError("frozen stock comparison uses the existing fixed candidate divisor 100")
    if len(integers) != 4 or len(reference) != 4:
        raise ValueError("four OHLC values required")
    pairs = [(Decimal(int(a)) / Decimal(divisor), Decimal(str(b)))
             for a, b in zip(integers, reference)]
    if len(pairs) != 4 or any(not b.is_finite() or b <= 0 for _, b in pairs):
        raise ValueError("four finite positive reference prices required")
    return "EXACT_MATCH" if all(a == b for a, b in pairs) else "DIFFERENT"


def compare_status(has_tdx, has_reference, basis, units_verified, numerical):
    if basis != "RAW":
        return "SOURCE_SEMANTICS_NOT_COMPARABLE"
    if not has_tdx or not has_reference:
        return "NO_VALID_REFERENCE"
    if not units_verified:
        return "SOURCE_UNIT_UNVERIFIED"
    return numerical


def supplier_frame(content, vendor, symbol, basis):
    # Reuse the existing strict identity, basis, dates and layout validator.
    response_rows(content, vendor, symbol, basis)
    text = content.decode("gbk" if vendor == "SOHU" else "utf-8")
    if vendor == "SOHU":
        match = re.fullmatch(r"\s*historySearchHandler\((.*)\);?\s*", text, re.DOTALL)
        payload = json.loads(match.group(1) if match else text)
        rows = [(r[0], r[1], r[6], r[5], r[2]) for r in payload[0]["hq"]] if payload else []
    else:
        code = symbol[-2:].lower() + symbol[:6]
        data = json.loads(text)["data"][code]
        rows = [(r[0], r[1], r[3], r[4], r[2]) for r in data.get("day" if basis == "RAW" else "hfqday", [])]
    frame = pd.DataFrame(rows, columns=["date", *FIELDS])
    frame["date"] = pd.to_datetime(frame["date"])
    return frame.set_index("date").sort_index()


def stat_inventory(roots, exclude):
    """Before/after metadata for pre-existing private files, including receipts."""
    found = {}
    for root in roots:
        for path in root.rglob("*"):
            if path.is_file() and exclude not in path.parents and path != exclude:
                s = path.stat()
                found[str(path)] = [s.st_size, s.st_mtime_ns]
    return found


def preservation_result(before, after):
    """A missing or modified pre-existing file fails preservation."""
    changed = sorted(name for name, value in before.items() if after.get(name) != value)
    return {"preexisting_files": len(before), "changed": changed,
            "status": "FAIL" if changed else "PASS",
            "check": "size_and_mtime; DAY/staging also SHA and full roundtrip"}
