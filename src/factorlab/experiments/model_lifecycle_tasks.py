"""Pinned model computation for the existing research runner."""
from dataclasses import asdict, replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from factorlab.dataset.identity import file_hash
from factorlab.dataset.sampling import HistorySampler
from factorlab.models.base import TrainingRequest
from factorlab.models.factory import DEFAULT_CATALOG, FeatureRef, ModelSpec, create_model, validate_spec
from factorlab.models.receipts import PredictionProvenance, receipt_from_scores


def pack_checkpoint(source, destination):
    """Transport unchanged trusted model.save bytes in a numeric-only NPZ."""
    payload = Path(source).read_bytes()
    np.savez(destination, model_bytes=np.frombuffer(payload, dtype=np.uint8))
    return hashlib.sha256(payload).hexdigest()


def _write(path, payload):
    Path(path).write_text(json.dumps(payload, sort_keys=True, allow_nan=False), encoding='utf-8')


def _keys(values):
    keys = pd.MultiIndex.from_tuples([(pd.Timestamp(date), symbol) for date, symbol in values],
                                    names=['date', 'symbol'])
    dates = pd.DatetimeIndex(keys.get_level_values('date'))
    if (keys.empty or keys.has_duplicates or dates.hasnans or dates.tz is not None
            or not dates.equals(dates.normalize())
            or any(not isinstance(s, str) or not s for s in keys.get_level_values('symbol'))):
        raise ValueError('Unique nonempty daily date/security keys required')
    return keys


def validate_inputs(inputs, stage, *, catalog=DEFAULT_CATALOG):
    if stage == 'fuse':
        definition = json.loads(Path(inputs['definition']).read_text(encoding='utf-8'))
        from factorlab.models.ensemble import EnsembleDefinition, EnsembleMember
        raw = dict(definition['ensemble'])
        raw['members'] = tuple(EnsembleMember(**member) for member in raw['members'])
        ensemble = EnsembleDefinition(**raw)
        names = {member.member_id for member in ensemble.members}
        if (definition['schema_version'] != 1 or set(inputs) != {'definition'} | names
                or set(definition['input_sha256']) != names
                or set(definition['receipt_ids']) != names):
            raise ValueError('Fusion inputs must exactly match declared membership')
        for name in names:
            if Path(inputs[name]).suffix != '.json' or file_hash(inputs[name]) != definition['input_sha256'][name]:
                raise ValueError('Fusion member input identity mismatch')
        return definition, ensemble
    expected = {'definition', 'data'} | ({'checkpoint'} if stage == 'infer' else set())
    if stage not in {'train', 'infer'} or set(inputs) != expected:
        raise ValueError('Model lifecycle requires train/infer and explicit definition/data/checkpoint bindings')
    if Path(inputs['definition']).suffix != '.json' or Path(inputs['data']).suffix != '.parquet':
        raise ValueError('Model definition JSON and data parquet required')
    definition = json.loads(Path(inputs['definition']).read_text(encoding='utf-8'))
    if definition['schema_version'] != 1:
        raise ValueError('Unsupported model computation schema')
    if set(definition['input_sha256']) != expected - {'definition'}:
        raise ValueError('Every computation input must be identity pinned')
    for name, digest in definition['input_sha256'].items():
        if file_hash(inputs[name]) != digest:
            raise ValueError('Model input identity mismatch: ' + name)
    raw = dict(definition['model_spec'])
    raw['features'] = tuple(FeatureRef(**ref) for ref in raw['features'])
    validated = validate_spec(ModelSpec(**raw), catalog)
    registration = catalog.resolve(validated.spec.model_id, validated.spec.implementation_version)
    supported = registration.capabilities.supported_losses
    loss = definition.get('loss', supported[0])
    metric = definition.get('validation_metric', loss)
    if loss not in supported or metric not in supported:
        raise ValueError('Model lifecycle loss and validation_metric must be supported by registration')
    definition.update(loss=loss, validation_metric=metric)
    if stage == 'infer':
        binary = registration.capabilities.prediction_kind == 'binary_probability'
        if binary != (definition['provenance']['score_semantics'] == 'binary_probability'):
            raise ValueError('Prediction semantics must match registered binary_probability capability')
        if binary and (definition['provenance']['model_id'] != validated.spec.model_id
                       or definition['provenance']['implementation_id'] != validated.spec.implementation_version):
            raise ValueError('Prediction provenance differs from registered binary model identity')
    if validated.spec.parameters.get('device', 'cpu') != 'cpu':
        raise ValueError('Model lifecycle currently admits CPU model backends only')
    return definition, validated


def run_model_lifecycle(inputs, output, *, stage, catalog=DEFAULT_CATALOG):
    import os
    import sys
    import time
    started = time.process_time()
    report = _run_model_lifecycle(inputs, output, stage=stage, catalog=catalog)
    if sys.platform == 'win32':
        import psutil
        peak = psutil.Process(os.getpid()).memory_info().peak_wset
    else:
        import resource
        high_water = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        peak = high_water if sys.platform == 'darwin' else high_water * 1024
    report['resources'] = dict(cpu_seconds=time.process_time() - started,
        process_lifetime_peak_working_set_bytes=peak,
        memory_measurement='process_lifetime_high_water_not_stage_allocation',
        actual_model_device='cpu', cuda_peak_bytes=0)
    return report


def _run_model_lifecycle(inputs, output, *, stage, catalog=DEFAULT_CATALOG):
    definition, validated = validate_inputs(inputs, stage, catalog=catalog)
    if stage == 'fuse':
        from factorlab.models.ensemble import fuse_predictions
        from factorlab.models.receipts import PredictionReceipt
        receipts = {name: PredictionReceipt.load(inputs[name], expected_id=identity)
                    for name, identity in definition['receipt_ids'].items()}
        result = fuse_predictions(validated, receipts,
            universe=_keys(definition['universe_keys']).to_frame(index=False),
            experiment_id=definition['experiment_id'], window_id=definition['window_id'])
        output = Path(output)
        output.mkdir(parents=True, exist_ok=True)
        result.receipt.save(output / 'prediction.json')
        result.contributions.to_parquet(output / 'contributions.parquet', index=False)
        result.coverage.to_parquet(output / 'coverage.parquet', index=False)
        return dict(stage=stage, prediction='prediction.json', receipt_id=result.receipt.receipt_id,
                    contributions='contributions.parquet', coverage='coverage.parquet')
    spec = validated.spec
    model = create_model(validated, catalog)
    requirement = catalog.resolve(spec.model_id, spec.implementation_version).requirements(spec)
    requirement = replace(requirement, availability_column=definition.get('availability_column'))
    frame = pd.read_parquet(inputs['data'])
    frame['date'] = pd.to_datetime(frame['date'])
    if frame.duplicated(['date', 'symbol']).any():
        raise ValueError('Duplicate model source keys')
    sampler = HistorySampler(frame, calendar=definition['calendar'], requirement=requirement)
    indexed = frame.set_index(['date', 'symbol'])
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)

    def sample(keys, role, clocks):
        batch = sampler.sample(keys, role=role, decision_times=clocks)
        if requirement.representation == 'sequence':
            return batch
        return pd.DataFrame(batch.values, index=batch.keys, columns=requirement.ordered_columns)

    if stage == 'train':
        train = _keys(definition['train_keys'])
        valid = _keys(definition['validation_keys']) if definition['validation_keys'] else None
        if valid is not None and (len(train.intersection(valid)) or
                train.get_level_values('date').max() >= valid.get_level_values('date').min()):
            raise ValueError('Train must strictly precede disjoint Validation')
        X = sample(train, 'train', definition.get('train_decision_times'))
        fixed = not requirement.target_required
        y = None if fixed else indexed.loc[train, definition['label_column']]
        validation = None
        valid_exits = None
        if valid is not None:
            if fixed:
                raise ValueError('Target-free model has no validation model selection')
            validation = (sample(valid, 'validation', definition.get('validation_decision_times')),
                          indexed.loc[valid, definition['label_column']])
            valid_exits = indexed.loc[valid, definition['label_exit_column']]
        result = model.train(TrainingRequest(
            X=X, y=y, validation=validation,
            loss=definition['loss'], validation_metric=definition['validation_metric'],
            label_exit_dates=None if fixed else indexed.loc[train, definition['label_exit_column']],
            validation_label_exit_dates=valid_exits,
            decision_cutoff=definition['decision_cutoff'],
            mature_label_boundary=definition['mature_label_boundary'],
            early_stopping_rounds=definition.get('early_stopping_rounds'),
            dataset_identity=definition['input_sha256']['data'], feature_identity=spec.features,
            model_identity=definition.get('model_identity', spec.model_id),
            input_layout=requirement.representation))
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / 'checkpoint'
            model.save(path)
            digest = pack_checkpoint(path, output / 'checkpoint.npz')
        training = dict(schema='FACTORLAB_MODEL_TRAINING_V1', checkpoint_sha256=digest,
                        model_spec=definition['model_spec'], training_result=asdict(result),
                        training_context=model.training_context_)
        _write(output / 'training.json', training)
        return dict(stage=stage, checkpoint='checkpoint.npz', training='training.json',
                    checkpoint_sha256=digest)

    model = load_checkpoint(inputs['checkpoint'], definition['model_spec'],
                            expected_sha256=definition['checkpoint_sha256'],
                            trusted_checkpoint=definition['trusted_checkpoint'], catalog=catalog)
    targets = _keys(definition['target_keys'])
    scores = model.predict(sample(targets, 'inference', definition['decision_times']))
    if not scores.index.equals(targets):
        raise ValueError('Prediction keys differ from declared targets')
    provenance = PredictionProvenance(**definition['provenance'])
    if provenance.artifact_id != definition['checkpoint_sha256']:
        raise ValueError('Prediction artifact identity differs from original checkpoint')
    rows = scores.rename('score').reset_index()
    now = datetime.now(timezone.utc).isoformat()
    receipt = receipt_from_scores(provenance, rows, generated_at=now, available_at=now,
                                  replay_available_at=definition.get('replay_available_at'))
    receipt.save(output / 'prediction.json')
    return dict(stage=stage, prediction='prediction.json', receipt_id=receipt.receipt_id)


def load_checkpoint(path, model_spec, *, expected_sha256, trusted_checkpoint,
                    catalog=DEFAULT_CATALOG):
    raw = dict(model_spec)
    raw["features"] = tuple(FeatureRef(**ref) for ref in raw["features"])
    validated = validate_spec(ModelSpec(**raw), catalog)
    spec = validated.spec
    if spec.parameters.get('device', 'cpu') != 'cpu':
        raise ValueError('Model lifecycle currently admits CPU model backends only')
    model = create_model(validated, catalog)
    registration = catalog.resolve(spec.model_id, spec.implementation_version)
    expected_parameters = registration.effective_parameters(model)
    if trusted_checkpoint is not True or Path(path).suffix != '.npz':
        raise ValueError('Explicit trusted numeric checkpoint transport required')
    with np.load(path, allow_pickle=False) as archive:
        if archive.files != ['model_bytes']:
            raise ValueError('Checkpoint transport must contain only model_bytes')
        values = archive['model_bytes']
        if values.dtype != np.uint8 or values.ndim != 1:
            raise ValueError('Checkpoint bytes must be a uint8 vector')
        payload = values.tobytes()
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise ValueError('Original checkpoint identity mismatch')
    with TemporaryDirectory() as temporary:
        path = Path(temporary) / 'checkpoint'
        path.write_bytes(payload)
        model = type(model).load(path)
    if registration.effective_parameters(model) != expected_parameters:
        raise ValueError('Checkpoint parameters differ from declared model specification')
    expected_features = tuple(ref.column for ref in spec.features)
    actual = getattr(model, 'feature_names', getattr(model, 'feature_names_', None))
    if actual is not None and tuple(actual) != expected_features:
        raise ValueError('Checkpoint feature order differs from declared model')
    return model
