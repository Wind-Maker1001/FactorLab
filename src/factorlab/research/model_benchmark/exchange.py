"""Portable, identity-bound arrays; no estimator deserialization across runtimes."""
from pathlib import Path
import json

import numpy as np
import pandas as pd

from factorlab.dataset.identity import file_hash, json_hash

QUALIFICATION = 'HISTORICAL_REUSE_PSEUDO_OOS'
ROLES = ('train', 'valid', 'test')


def write_bundle(destination, frames, features, *, identity):
    """Write one fold, already train-only preprocessed, with independent targets.

    Frames contain date, symbol, label (fitting scale), economic_label and
    sample_weight. A missing economic label does not remove an inference row.
    ``identity`` binds source, feature definitions, preprocessing, window rules
    and the frozen protocol; numerical arrays use little-endian float64.
    """
    root = Path(destination)
    root.mkdir(parents=True, exist_ok=False)
    names = tuple(features)
    if not names or len(set(names)) != len(names):
        raise ValueError('Features must be ordered, nonempty and unique')
    if set(frames) != set(ROLES):
        raise ValueError('Exactly train, valid and test frames are required')
    artifacts, partitions = {}, {}
    all_keys = []
    for role in ROLES:
        frame = frames[role].sort_values(['date', 'symbol']).reset_index(drop=True)
        keys = frame[['date', 'symbol']].copy()
        keys['date'] = pd.to_datetime(keys.date).dt.strftime('%Y-%m-%d')
        if keys.empty or keys.isna().any().any() or keys.duplicated().any():
            raise ValueError('Nonempty unique security/date keys are required')
        x = frame[list(names)].to_numpy(dtype='<f8', copy=True)
        y = frame.label.to_numpy(dtype='<f8', copy=True)
        weights = frame.sample_weight.to_numpy(dtype='<f8', copy=True)
        if not np.isfinite(x).all() or not np.isfinite(weights).all() or (weights < 0).any() or weights.sum() <= 0:
            raise ValueError('Finite preprocessed features and nonnegative positive-total weights required')
        if role != 'test' and not np.isfinite(y).all():
            raise ValueError('Training and validation labels must be finite')
        keys.to_csv(root / (role + '.csv'), index=False, lineterminator='\n')
        np.savez(root / (role + '.npz'), features=x, label=y,
                 economic_label=frame.economic_label.to_numpy(dtype='<f8', copy=True),
                 sample_weight=weights)
        for suffix in ('.csv', '.npz'):
            name = role + suffix
            artifacts[name] = file_hash(root / name)
        partitions[role] = dict(rows=len(frame), start=keys.date.min(), end=keys.date.max())
        all_keys.append(keys.assign(role=role))
    combined = pd.concat(all_keys, ignore_index=True)
    if combined.duplicated(['date', 'symbol']).any():
        raise ValueError('Window roles overlap')
    if not (partitions['train']['end'] < partitions['valid']['start'] and
            partitions['valid']['end'] < partitions['test']['start']):
        raise ValueError('Fold roles must be chronological and disjoint')
    manifest = dict(schema_version=1, qualification=QUALIFICATION,
                    features=list(names), dtype='<f8', identity=identity,
                    partitions=partitions, artifacts=artifacts)
    manifest['bundle_id'] = json_hash(manifest)
    (root / 'manifest.json').write_text(json.dumps(manifest, indent=2, allow_nan=False), encoding='utf-8')
    return manifest


def read_bundle(source):
    """Verify exchanged content and load fresh arrays for a single model arm."""
    root = Path(source)
    manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    payload = {k: v for k, v in manifest.items() if k != 'bundle_id'}
    if manifest['schema_version'] != 1 or manifest['bundle_id'] != json_hash(payload):
        raise ValueError('Unsupported or altered matrix manifest')
    expected = {role + suffix for role in ROLES for suffix in ('.csv', '.npz')}
    if set(manifest['artifacts']) != expected:
        raise ValueError('Unexpected matrix artifact inventory')
    frames = {}
    for name, digest in manifest['artifacts'].items():
        if file_hash(root / name) != digest:
            raise ValueError('Matrix artifact identity mismatch: ' + name)
    for role in ROLES:
        keys = pd.read_csv(root / (role + '.csv'), dtype={'date': str, 'symbol': str})
        with np.load(root / (role + '.npz'), allow_pickle=False) as arrays:
            x = arrays['features'].copy()
            if x.shape != (len(keys), len(manifest['features'])) or x.dtype != np.dtype('<f8'):
                raise ValueError('Matrix shape or dtype differs from receipt')
            frame = pd.DataFrame(x, columns=manifest['features'])
            for name in ('label', 'economic_label', 'sample_weight'):
                values = arrays[name]
                if values.shape != (len(keys),):
                    raise ValueError('Target/weight dimensions differ from matrix')
                frame[name] = values
        frames[role] = pd.concat([keys, frame], axis=1)
    return manifest, frames


def prediction_receipt(keys, scores, *, model_id, artifact_id, bundle_id,
                       feature_id, training_cutoff, training_completed_at,
                       prediction_available_at, prediction_at, role):
    """Minimal exchange bridge pending the general prediction receipt contract.

    Historical availability is not backdated: actual completion and availability
    timestamps accompany the historical signal timestamp and reuse qualification.
    """
    result = keys[['date', 'symbol']].copy()
    score = np.asarray(scores, dtype=float)
    if score.shape != (len(result),) or np.isinf(score).any():
        raise ValueError('Scores must be aligned finite-or-missing scalar predictions')
    if result.duplicated().any() or role not in ROLES:
        raise ValueError('Unique prediction identities and explicit window role required')
    completed, available = pd.Timestamp(training_completed_at), pd.Timestamp(prediction_available_at)
    if completed.tzinfo is None or available.tzinfo is None or available < completed:
        raise ValueError('Availability must be timezone-aware and not precede model completion')
    result['score'] = score
    result['status'] = np.where(np.isnan(score), 'MISSING', 'AVAILABLE')
    for name, value in dict(model_id=model_id, artifact_id=artifact_id, data_id=bundle_id,
                            feature_id=feature_id, training_cutoff=training_cutoff,
                            training_completed_at=completed.isoformat(),
                            prediction_available_at=available.isoformat(),
                            prediction_at=prediction_at, role=role,
                            score_semantics='higher_expected_fitting_label',
                            qualification=QUALIFICATION).items():
        result[name] = value
    return result
