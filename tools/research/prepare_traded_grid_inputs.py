"""Admit the frozen traded-Grid snapshot and write split references without replay."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd


def prepare(snapshot, protocol, output):
    snapshot, protocol, output = Path(snapshot), Path(protocol), Path(output)
    spec = json.loads(protocol.read_text(encoding='utf-8'))
    source = spec['source']
    if snapshot.name != source['snapshot']:
        raise ValueError('Grid snapshot generation differs from frozen protocol')
    raw = (snapshot / 'manifest.json').read_bytes()
    if sha256(raw).hexdigest() != source['manifest_sha256']:
        raise ValueError('Grid snapshot manifest differs from frozen protocol')
    manifest = json.loads(raw)
    if manifest['data_version'] != source['data_version']:
        raise ValueError('Grid snapshot version differs from frozen protocol')
    bars_bytes = (snapshot / 'bars.parquet').read_bytes()
    if sha256(bars_bytes).hexdigest() != source['bars_sha256']:
        raise ValueError('Grid bars differ from frozen protocol')
    from io import BytesIO
    bars = pd.read_parquet(BytesIO(bars_bytes))
    times = pd.DatetimeIndex(pd.to_datetime(bars.open_time, utc=True))
    expected = pd.date_range(*spec['window'], freq='h', inclusive='left')
    if not times.equals(expected):
        raise ValueError('Grid bars do not match the complete frozen hourly calendar')
    splits = {}
    for name in ('train', 'validation', 'test'):
        start, end = map(pd.Timestamp, spec[name])
        positions = ((times >= start) & (times < end)).nonzero()[0]
        splits[name] = dict(start=spec[name][0], end_exclusive=spec[name][1],
                            first_row=int(positions[0]), stop_row=int(positions[-1])+1,
                            rows=len(positions))
    receipt = dict(study_id=spec['study_id'], status='DATA_PREPARED_REPLAY_DEFERRED',
        protocol_sha256=sha256(protocol.read_bytes()).hexdigest(),
        source=source, rows=len(bars), splits=splits,
        qualification=spec['qualification'], new_accounts_executed=0,
        funding_feedback=False, funding_overlay_status='RECEIPT_BINDING_DEFERRED_BEFORE_REPLAY',
        reproduction=dict(snapshot_argument='<certified-run-directory>',
                          protocol=protocol.name))
    with output.open('x', encoding='utf-8') as stream:
        json.dump(receipt, stream, indent=2, allow_nan=False)
        stream.write('\n')
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', required=True, type=Path)
    parser.add_argument('--protocol', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(prepare(args.snapshot, args.protocol, args.output), indent=2))


if __name__ == '__main__':
    main()
