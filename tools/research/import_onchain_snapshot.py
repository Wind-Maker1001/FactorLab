"""Import a local Coin Metrics JSON snapshot into the existing research version store."""
import argparse
import json
from pathlib import Path
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from factorlab.data.evidence import archive_bytes, utc_now
from factorlab.integrations.binance.client import _write_json
from factorlab.research.data_versions import DataVersionStore
from factorlab.research.onchain import SOURCE, normalize_snapshot


def import_snapshot(root, path, source_url, *, now=utc_now):
    """First local acquisition is the conservative knowledge boundary."""
    root = Path(root).resolve()
    content, acquired = Path(path).read_bytes(), now()
    frames = normalize_snapshot(content, acquired)
    source = root / 'acquisitions' / uuid4().hex
    source.mkdir(parents=True)
    receipts = source / 'receipts'
    artifact = archive_bytes(content, receipts / 'raw' / uuid4().hex, SOURCE, source_url, acquired)
    (receipts / 'requests').mkdir()
    _write_json(receipts / 'requests' / 'snapshot.json', dict(endpoint='coinmetricsSnapshot', params={},
        status=200, url=source_url, acquired_at=acquired, sha256=artifact.sha256,
        raw_path=Path(artifact.path).relative_to(receipts).as_posix()))
    report = dict(datasets=['onchain'], symbols={}, receipt_root=str(receipts.resolve()),
                  source=SOURCE, knowledge_time='FIRST_LOCAL_ACQUISITION_NOT_ORIGINAL_PUBLICATION')
    for symbol, frame in frames.items():
        directory = source / symbol
        directory.mkdir()
        frame.to_parquet(directory / 'onchain.parquet', index=False)
        report['symbols'][symbol] = dict(errors=[], onchain=dict(rows=len(frame),
            first=frame.observation_time.min().isoformat(), last=frame.observation_time.max().isoformat(),
            metric_nonnull=frame[['AdrActCnt', 'SplyExNtv', 'FlowInExUSD', 'FlowOutExUSD']].count().to_dict(),
            coverage='OBSERVED_SNAPSHOT_ONLY;NO_FILL;REVISIONS_POSSIBLE'))
    _write_json(source / 'qualification_manifest.json', report)
    return DataVersionStore(root).update(source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--source-url', required=True)
    args = parser.parse_args()
    manifest = import_snapshot(args.root, args.input, args.source_url)
    print(json.dumps({'version_id': manifest['version_id'], 'coverage': manifest['symbols']}))


if __name__ == '__main__':
    main()
