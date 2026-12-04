"""Publish independent receipts from preserved R01 workers, without fitting."""
import json
from pathlib import Path

import pandas as pd

from factorlab.dataset.identity import file_hash, json_hash
from .exchange import read_bundle


def shared_calendar(snapshot, manifest):
    """Recover the label calendar from the identity-bound original Yahoo bars."""
    calendars = []
    for symbol, digest in manifest['identity']['raw_artifacts'].items():
        path = Path(snapshot) / 'raw' / (symbol + '.json')
        if file_hash(path) != digest:
            raise ValueError('Original Yahoo artifact identity mismatch: ' + symbol)
        raw = json.loads(path.read_text(encoding='utf-8'))['chart']['result'][0]
        dates = pd.to_datetime(raw['timestamp'], unit='s', utc=True).tz_convert(
            'America/New_York').tz_localize(None).normalize()
        calendars.append(pd.DatetimeIndex(dates))
    if any(not dates.equals(calendars[0]) for dates in calendars[1:]):
        raise ValueError('Original Yahoo securities do not share one calendar')
    return calendars[0]


def maturity_evidence(manifest, frames, calendar):
    """Keep observed label exits separate from the legacy signal-date cutoff."""
    exits = {}
    for role in ('train', 'valid'):
        signals = pd.DatetimeIndex(pd.to_datetime(frames[role].date.unique()))
        positions = calendar.get_indexer(signals)
        if (positions < 0).any() or (positions + 2 >= len(calendar)).any():
            raise ValueError('Fitting signals lack original calendar label exits')
        exits[role] = calendar[positions + 2].max().strftime('%Y-%m-%d')
    cutoff = manifest['partitions']['train']['end']
    representable = exits['train'] <= cutoff
    return dict(training_cutoff=cutoff, observed_train_label_exit=exits['train'],
                observed_validation_label_exit=exits['valid'],
                max_label_exit=exits['train'] if representable else None,
                issue=None if representable else
                'LEGACY_SIGNAL_CUTOFF_PRECEDES_FITTING_LABEL_EXIT: max_label_exit unknown; cutoff preserved')


def upgrade_suite(suite, bundles, snapshot, output):
    """Use the public P20-03 upgrade_exchange API; publish exclusively to a new root."""
    from factorlab.models.receipts import upgrade_exchange

    suite, bundles, output = Path(suite), Path(bundles), Path(output)
    output.mkdir(parents=True, exist_ok=False)
    bundle_cache = {}
    entries = []
    for result_path in sorted(suite.glob('*/model/result.json')):
        result = json.loads(result_path.read_text(encoding='utf-8'))
        if json_hash({k: v for k, v in result.items() if k != 'result_id'}) != result['result_id']:
            raise ValueError('Worker result identity mismatch')
        identity = result['identity']
        fold = str(identity['source']['fold'])
        if fold not in bundle_cache:
            manifest, frames = read_bundle(bundles / fold)
            evidence = maturity_evidence(manifest, frames, shared_calendar(snapshot, manifest))
            bundle_cache[fold] = manifest, frames, evidence
        manifest, frames, evidence = bundle_cache[fold]
        if identity['bundle_id'] != manifest['bundle_id'] or identity['source'] != manifest['identity']:
            raise ValueError('Worker and original bundle differ')
        checkpoint = result_path.parent / result['checkpoint']['path']
        if file_hash(checkpoint) != result['checkpoint']['sha256']:
            raise ValueError('Original model artifact identity mismatch')
        arm = result_path.parent.parent.name
        destination = output / arm
        destination.mkdir()
        selection_used = identity['model'] == 'lightgbm'
        for role, artifact in result['predictions'].items():
            source = result_path.parent / artifact['path']
            if file_hash(source) != artifact['sha256']:
                raise ValueError('Original prediction identity mismatch')
            frame = pd.read_csv(source, dtype={'date': str, 'symbol': str})
            if not frame[['date', 'symbol']].equals(frames[role][['date', 'symbol']]):
                raise ValueError('Prediction and bundle keys differ')
            expected = dict(model_id=result['model_id'], artifact_id=result['checkpoint']['sha256'],
                            data_id=manifest['bundle_id'], feature_id=manifest['identity']['feature_id'],
                            training_cutoff=evidence['training_cutoff'], role=role,
                            training_completed_at=result['trained_at'])
            for name, value in expected.items():
                if not frame[name].eq(value).all():
                    raise ValueError('Worker exchange provenance mismatch: ' + name)
            receipt = upgrade_exchange(
                frame, implementation_id=result['implementation'],
                training_data_id=manifest['bundle_id'], experiment_id=identity['protocol_id'],
                window_id=fold, source_ids=(result['result_id'], artifact['sha256'], manifest['bundle_id']),
                max_label_exit=evidence['max_label_exit'], selection_used=selection_used,
                selection_label_exit=evidence['observed_validation_label_exit'] if selection_used else None)
            target = destination / (role + '.receipt.json')
            receipt.save(target)
            entries.append(dict(arm=arm, role=role, path=str(target.relative_to(output)),
                                receipt_id=receipt.receipt_id, rows=len(frame),
                                selection_used=selection_used, maturity=evidence))
    summary = dict(schema='R01_RECEIPT_UPGRADE_V1', receipts=entries,
                   generated_at=None, artifact_available_at=None)
    with (output / 'upgrade.json').open('x', encoding='utf-8') as stream:
        json.dump(summary, stream, indent=2, allow_nan=False)
    return summary
