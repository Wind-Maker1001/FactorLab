"""Inspect bounded original receipt descriptors, without executing downloaded content."""
import argparse
import json
from pathlib import Path

p = argparse.ArgumentParser(__doc__)
p.add_argument('--bindings', type=Path, required=True)
p.add_argument('--output', type=Path, required=True)
a = p.parse_args()
result = {}
for venue, binding in json.loads(a.bindings.read_text()).items():
    root = Path(binding['root'])
    examples = []
    inspected = 0
    for path in sorted((root / 'receipts' / 'requests').iterdir())[:2000]:
        inspected += 1
        receipt = json.loads(path.read_text())
        params = receipt.get('params', {})
        instrument = params.get('symbol', params.get('contract'))
        if instrument not in {'BTCUSDT', 'BTC_USDT'}:
            continue
        raw = root / 'receipts' / receipt['raw_path'] if receipt.get('raw_path') else None
        example = {'descriptor': str(path), 'endpoint': receipt.get('endpoint'),
                   'params': params, 'status': receipt.get('status'),
                   'acquired_at': receipt.get('acquired_at'), 'raw_path': str(raw),
                   'raw_exists': raw.is_file() if raw else False,
                   'declared_sha256': receipt.get('sha256')}
        if raw and raw.is_file():
            payload = json.loads(raw.read_bytes())
            example['payload_type'] = type(payload).__name__
            example['payload_items_or_keys'] = len(payload) if isinstance(payload, list) else list(payload)[:8]
        examples.append(example)
        if len(examples) == 2:
            break
    result[venue] = {'inspected_descriptors': inspected, 'examples': examples,
                     'scope': 'Two BTC receipt/raw examples only; not a complete row-level lineage certification.'}
with a.output.open('x', encoding='utf-8') as out:
    json.dump(result, out, indent=2)
    out.write('\n')
print(json.dumps(result, indent=2))
