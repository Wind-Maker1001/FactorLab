"""Lossless deployment receipts with transaction-local immutable state blocks."""
import hashlib
import json
import zlib

from factorlab.trading.storage import decode, encode


STATE_BLOCK_THRESHOLD = 4096
FORMAT = 'factorlab.deployment-receipt.v1'


def _bytes(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True,
                      allow_nan=False).encode('utf-8')


def create_state_blocks(db):
    db.execute('CREATE TABLE IF NOT EXISTS instance_state_blocks ('
        'digest BLOB PRIMARY KEY, payload BLOB NOT NULL) WITHOUT ROWID')


def encode_receipt(db, receipt):
    """Save blocks inside the caller's transaction and return the receipt envelope."""
    if not db.in_transaction:
        raise RuntimeError('receipt encoding requires an active transaction')
    node = encode(receipt)
    values = dict(node['map'])
    decision = dict(values['decision']['map'])
    state = decision.get('state')
    references = []
    if state is not None:
        for position, pair in enumerate(state['map']):
            content = _bytes(pair[1])
            if len(content) < STATE_BLOCK_THRESHOLD:
                continue
            digest = hashlib.sha256(content).digest()
            saved = db.execute('SELECT payload FROM instance_state_blocks WHERE digest=?',
                               (digest,)).fetchone()
            if saved is None:
                compressed = zlib.compress(content, 6)
                if len(compressed) + 96 >= len(content):
                    continue
                db.execute('INSERT INTO instance_state_blocks VALUES(?,?)', (digest, compressed))
            elif zlib.decompress(saved[0]) != content:
                raise ValueError('immutable deployment state block content conflict')
            references.append([position, digest.hex()])
            pair[1] = None
    return _bytes(dict(format=FORMAT, receipt=node, references=references)).decode('utf-8')


def receipt_node(db, text):
    """Return the original typed-JSON node from either persisted representation."""
    node = json.loads(text)
    if 'format' not in node:
        return node
    if node['format'] != FORMAT:
        raise ValueError('unsupported deployment receipt format')
    receipt = node['receipt']
    references = node['references']
    if references:
        state = dict(dict(receipt['map'])['decision']['map'])['state']['map']
        for position, identity in references:
            digest = bytes.fromhex(identity)
            saved = db.execute('SELECT payload FROM instance_state_blocks WHERE digest=?',
                               (digest,)).fetchone()
            if saved is None:
                raise ValueError('missing deployment state block: ' + identity)
            content = zlib.decompress(saved[0])
            if hashlib.sha256(content).digest() != digest:
                raise ValueError('deployment state block identity mismatch: ' + identity)
            state[position][1] = json.loads(content)
    return receipt


def decode_receipt(db, text):
    return decode(receipt_node(db, text))


def validate_receipt_storage(db):
    """Validate block identities and reference closure with bounded memory."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='instance_state_blocks'").fetchone():
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='instance_decisions'").fetchone():
            if db.execute('SELECT 1 FROM instance_decisions WHERE result LIKE ? LIMIT 1',
                          ('{\"format\":%',)).fetchone():
                raise ValueError('missing deployment state block table')
        return
    for digest, payload in db.execute('SELECT digest,payload FROM instance_state_blocks'):
        if hashlib.sha256(zlib.decompress(payload)).digest() != digest:
            raise ValueError('deployment state block identity mismatch')
    for text, in db.execute('SELECT result FROM instance_decisions'):
        node = json.loads(text)
        if 'format' not in node:
            continue
        if node['format'] != FORMAT:
            raise ValueError('unsupported deployment receipt format')
        for _, identity in node['references']:
            if db.execute('SELECT 1 FROM instance_state_blocks WHERE digest=?',
                          (bytes.fromhex(identity),)).fetchone() is None:
                raise ValueError('missing deployment state block: ' + identity)
