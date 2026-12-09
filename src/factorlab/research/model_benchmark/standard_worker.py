"""One public TrainingRequest attempt against the new standard panel family."""
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.dataset.identity import IDENTITY_ATTR, file_hash, json_hash
from factorlab.dataset.preprocessing import TrainFittedPreprocessor, SequenceFittedPreprocessor
from factorlab.dataset.sampling import HistorySampler
from factorlab.models.base import TrainingRequest
from factorlab.models.factory import ModelSpec, FeatureRef, create_model, validate_spec, DEFAULT_CATALOG
from .exchange import prediction_receipt


def load_protocol(path):
    """Load caller-owned training choices without admitting a historical study."""
    protocol = json.loads(Path(path).read_text(encoding='utf-8'))
    if protocol['preprocessing']['method'] != 'train_mean_population_std':
        raise ValueError('Standard training requires train_mean_population_std preprocessing')
    return protocol


def model_spec(protocol, model, features, seed):
    if model not in ('factor_score', 'ridge', 'lightgbm', 'xgboost', 'mlp', 'gru'):
        raise ValueError('Unknown standard model')
    allowed_seeds = ((protocol['seeds']['primary'],) if model in ('ridge', 'factor_score')
                     else protocol['seeds']['stochastic'])
    if seed not in allowed_seeds:
        raise ValueError('Seed outside caller protocol')
    if model == 'factor_score':
        version, params = 'legacy-v1', {'weights': {'MOM20': 1.0}}
    else:
        params = dict(protocol['models'][model])
        version = params.pop('implementation_version')
        params.pop('seed_policy', None)
        params.pop('early_stopping_rounds', None)
        if model == 'xgboost':
            params = dict(params['constructor'])
        elif model == 'lightgbm':
            params['n_estimators'] = params.pop('num_boost_round')
            params.pop('threads', None)
            params['preprocessing'] = 'external'
        elif model == 'ridge':
            params['preprocessing'] = 'external'
        else:
            params['device'] = protocol['training']['device']
    refs = tuple(FeatureRef(name, name, protocol['study_id'], json_hash({'name': name, 'protocol': json_hash(protocol)})) for name in features)
    return ModelSpec(model, version, params, refs, None if model == 'factor_score' else seed,
                     1 if model in ('factor_score', 'ridge') else protocol['training']['threads'], 'research_v2')


def run_standard(manifest_path, protocol_path, model, seed, output):
    protocol = load_protocol(protocol_path)
    model_root = Path(__file__).resolve().parents[2] / 'models'
    if any(file_hash(model_root / name) != digest for name, digest in protocol['public_model_sources'].items()):
        raise ValueError('Public model sources differ from frozen candidate')
    manifest_path, output = Path(manifest_path), Path(output)
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if manifest['protocol_id'] != json_hash(protocol):
        raise ValueError('Prepared panel protocol differs from frozen protocol')
    panel_path = manifest_path.parent.parent / 'panel.parquet'
    if file_hash(panel_path) != manifest['panel_sha256']:
        raise ValueError('Prepared panel identity differs')
    dataset = pd.read_parquet(panel_path)
    dataset.attrs[IDENTITY_ATTR] = manifest['dataset_identity']
    features = ['MOM20'] if model == 'factor_score' else manifest['features']
    spec = model_spec(protocol, model, features, seed)
    fitted = create_model(validate_spec(spec))
    frames = {role: dataset.loc[dataset.date.between(part['start'], part['end'])].copy()
              for role, part in manifest['partitions'].items()}
    for role in ('train', 'valid'):
        frames[role] = frames[role].loc[np.isfinite(frames[role].label)].copy()
    cutoff, boundary = manifest['decision_cutoff'], manifest['mature_label_boundary']
    train = frames['train']
    if model == 'gru':
        requirement = DEFAULT_CATALOG.resolve(model, spec.implementation_version).requirements(spec)
        sampler = HistorySampler(dataset, calendar=manifest['calendar'], requirement=requirement)
        inputs = {role: sampler.sample(pd.MultiIndex.from_frame(frame[['date', 'symbol']]),
                                       role='validation' if role == 'valid' else role)
                  for role, frame in frames.items()}
        processor = SequenceFittedPreprocessor.fit((inputs['train'],), dataset_identity=manifest['dataset_identity'],
            training_keys=train[['date', 'symbol', 'exit_date']], features=features,
            decision_cutoff=cutoff, mature_label_boundary=boundary)
    else:
        processor = TrainFittedPreprocessor.fit(dataset, role='train', training_keys=train[['date', 'symbol']],
            features=features, decision_cutoff=cutoff, mature_label_boundary=boundary)
        if model == 'mlp':
            inputs = {role: frame.set_index(['date', 'symbol'])[features] for role, frame in frames.items()}
        else:
            transformed = processor.transform(dataset).astype('float32')
            inputs = {role: transformed.loc[frame.index].set_axis(pd.MultiIndex.from_frame(frame[['date', 'symbol']]))
                      for role, frame in frames.items()}
    targets = {role: pd.Series(frame.label.to_numpy(), index=inputs[role].keys if model == 'gru' else inputs[role].index)
               for role, frame in frames.items()}
    exits = {role: pd.Series(frame.exit_date.to_numpy(), index=targets[role].index) for role, frame in frames.items()}
    neural = model in ('mlp', 'gru')
    early = None if model in ('ridge', 'factor_score') else protocol['models'][model]['early_stopping_rounds']
    request = TrainingRequest(inputs['train'], None if model == 'factor_score' else targets['train'],
        validation=None if model == 'factor_score' else (inputs['valid'], targets['valid']),
        early_stopping_rounds=early, decision_cutoff=cutoff, mature_label_boundary=boundary,
        label_exit_dates=exits['train'], validation_label_exit_dates=None if model == 'factor_score' else exits['valid'],
        dataset_identity=manifest['dataset_identity']['identity_hash'], feature_identity=spec.features,
        preprocessing_state=processor.to_state(), preprocessor=processor if neural else None,
        input_layout='sequence' if model == 'gru' else 'tabular', seed=spec.seed,
        threads=protocol['training']['threads'] if model in ('lightgbm', 'xgboost', 'mlp', 'gru') else None)
    output.mkdir(parents=True, exist_ok=False)
    result = fitted.train(request)
    checkpoint = output / 'checkpoint.pkl'
    fitted.save(checkpoint)
    processor.save(output / 'preprocessing.json')
    records = []
    for role, frame in frames.items():
        scores = fitted.predict(inputs[role]).to_numpy()
        generated_at = datetime.now(timezone.utc).isoformat()
        receipt = prediction_receipt(frame, scores, model_id=json_hash(dict(model=model, seed=seed, protocol=json_hash(protocol), family=manifest['family'])), artifact_id=file_hash(checkpoint),
            bundle_id=manifest['dataset_identity']['identity_hash'], feature_id=json_hash(features),
            training_cutoff=boundary, training_completed_at=result.training_completed_at,
            prediction_available_at=generated_at, prediction_at=frame.date.to_numpy(), role=role)
        receipt['label'], receipt['economic_label'] = frame.label.to_numpy(), frame.economic_label.to_numpy()
        receipt.to_csv(output / (role + '_predictions.csv'), index=False)
        from factorlab.models.receipts import PredictionProvenance, PredictionReceipt
        provenance = PredictionProvenance(
            model_id=str(receipt.model_id.iloc[0]), implementation_id=spec.implementation_version,
            artifact_id=file_hash(checkpoint), training_data_id=manifest['dataset_identity']['identity_hash'],
            feature_id=json_hash(features), prediction_data_id=manifest['dataset_identity']['identity_hash'],
            training_cutoff=boundary, training_completed_at=result.training_completed_at,
            artifact_available_at=result.available_at, max_label_exit=str(train.exit_date.max().date()),
            role='validation' if role == 'valid' else role, score_semantics='higher_expected_fitting_label',
            qualification=protocol['qualification'], experiment_id=f"{manifest['family']}-{model}-{seed}",
            window_id=str(manifest['year']), preprocessor_id=processor.state_hash,
            selection_label_exit=str(frames['valid'].exit_date.max().date()) if early else None,
            selection_used=early is not None)
        public_frame = receipt[['date', 'symbol', 'score', 'status']].copy()
        public_frame['generated_at'], public_frame['available_at'] = generated_at, generated_at
        PredictionReceipt(provenance, public_frame).save(output / (role + '_receipt.json'))
        records.append(receipt)
    pd.concat(records, ignore_index=True).to_csv(output / 'predictions.csv', index=False)
    summary = dict(schema_version=1, model=model, seed=seed, family=manifest['family'], year=manifest['year'],
        training_result=asdict(result), preprocessing=processor.to_state(),
        checkpoint=dict(path=checkpoint.name, sha256=file_hash(checkpoint)),
        identity=dict(protocol_id=json_hash(protocol), dataset_identity=manifest['dataset_identity'],
                      environment=dict(python=__import__('sys').version)),
        qualification=protocol['qualification'])
    (output / 'result.json').write_text(json.dumps(summary, indent=2, default=str), encoding='utf-8')
    return summary
