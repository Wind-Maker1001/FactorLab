"""Single-process model arms on the verified external benchmark matrix."""
from datetime import datetime, timezone
from importlib.metadata import version
import json
from pathlib import Path
import platform
import sys
from time import perf_counter, process_time
import tracemalloc

import numpy as np
import pandas as pd

from factorlab.dataset.identity import file_hash, json_hash
from .exchange import ROLES, QUALIFICATION, prediction_receipt, read_bundle


def _utc():
    return datetime.now(timezone.utc).isoformat()


def _qlib_dataset(frames, features, output):
    import qlib
    from qlib.data.dataset import DatasetH
    from qlib.data.dataset.handler import DataHandlerLP

    qlib.init(exp_manager={
        'class': 'MLflowExpManager', 'module_path': 'qlib.workflow.expm',
        'kwargs': {'uri': (output / 'mlruns').resolve().as_uri(),
                   'default_exp_name': 'model_benchmark'}}, skip_if_reg=False)
    blocks = []
    segments = {}
    for role, frame in frames.items():
        index = pd.MultiIndex.from_arrays(
            [pd.to_datetime(frame.date), frame.symbol], names=['datetime', 'instrument'])
        block = frame[features + ['label']].copy()
        block.index = index
        block.columns = pd.MultiIndex.from_tuples(
            [('feature', name) for name in features] + [('label', 'LABEL0')])
        blocks.append(block)
        segments[role] = (index.get_level_values('datetime').min(),
                          index.get_level_values('datetime').max())
    return DatasetH(handler=DataHandlerLP.from_df(pd.concat(blocks).sort_index()), segments=segments)


def _fit(frames, features, protocol, framework, model, seed, output):
    train, valid = frames['train'], frames['valid']
    history = {}
    dataset = None
    if framework == 'qlib':
        dataset = _qlib_dataset(frames, features, output)
    if model == 'factor_score':
        if framework == 'fl':
            from factorlab.models.factor_score import FactorScoreModel
            fitted = FactorScoreModel(protocol['factor_score_weights']).fit(train[features], train.label)
            predict = lambda role: fitted.predict(frames[role][features]).to_numpy()
            implementation = 'factorlab.models.factor_score.FactorScoreModel'
        else:
            weights = np.array([protocol['factor_score_weights'].get(name, 0.0) for name in features])
            predict = lambda role: frames[role][features].to_numpy() @ weights
            implementation = 'benchmark_named_factor_score_arithmetic_reference_not_qlib_upstream_model'
        checkpoint = output / 'factor_score.json'
        checkpoint.write_text(json.dumps(protocol['factor_score_weights'], sort_keys=True), encoding='utf-8')
        return predict, checkpoint, history, None, implementation
    parameters = protocol['models'][model]
    if model == 'ridge':
        if framework == 'fl':
            from factorlab.models.ridge import RidgeResearchModel
            fitted = RidgeResearchModel(**parameters, feature_names=features, random_seed=seed)
            fitted.fit(train[features], train.label)
            estimator = fitted.estimator_
            predict = lambda role: fitted.predict(frames[role][features]).to_numpy()
            implementation = 'factorlab.models.ridge.RidgeResearchModel'
        else:
            from qlib.contrib.model.linear import LinearModel
            fitted = LinearModel(estimator='ridge', alpha=parameters['alpha'],
                                 fit_intercept=parameters['fit_intercept'], include_valid=False)
            fitted.fit(dataset)
            estimator = fitted
            predict = lambda role: _aligned(fitted.predict(dataset, segment=role), frames[role])
            implementation = 'qlib.contrib.model.linear.LinearModel'
        checkpoint = output / 'coefficients.npz'
        np.savez(checkpoint, coefficients=estimator.coef_, intercept=estimator.intercept_,
                 features=np.array(features))
        return predict, checkpoint, history, None, implementation
    common = dict(learning_rate=parameters['learning_rate'], max_depth=parameters['max_depth'],
                  num_leaves=parameters['num_leaves'], min_child_samples=parameters['min_child_samples'],
                  deterministic=parameters['deterministic'], force_col_wise=parameters['force_col_wise'])
    if framework == 'fl':
        from factorlab.models.lightgbm import LightGBMResearchModel
        fitted = LightGBMResearchModel(
            **common, feature_names=features, n_estimators=parameters['num_boost_round'],
            random_seed=seed, n_jobs=parameters['threads'], preprocessing='external',
            feature_fraction=1.0, bagging_fraction=1.0, bagging_freq=0,
            reg_alpha=0.0, reg_lambda=0.0)
        fitted.fit(train[features], train.label, validation=(valid[features], valid.label),
                   early_stopping_rounds=parameters['early_stopping_rounds'])
        booster = fitted.estimator_.booster_
        history = fitted.estimator_.evals_result_
        predict = lambda role: fitted.predict(frames[role][features]).to_numpy()
        implementation = 'factorlab.models.lightgbm.LightGBMResearchModel'
    else:
        from qlib.contrib.model.gbdt import LGBModel
        from qlib.workflow import R
        fitted = LGBModel(**common, num_boost_round=parameters['num_boost_round'],
                          early_stopping_rounds=parameters['early_stopping_rounds'],
                          seed=seed, bagging_seed=seed, feature_fraction_seed=seed,
                          data_random_seed=seed, num_threads=parameters['threads'], feature_fraction=1.0,
                          bagging_fraction=1.0, bagging_freq=0, lambda_l1=0.0, lambda_l2=0.0)
        with R.start(experiment_name='model_benchmark'):
            fitted.fit(dataset, evals_result=history, verbose_eval=0)
        booster = fitted.model
        predict = lambda role: _aligned(fitted.predict(dataset, segment=role), frames[role])
        implementation = 'qlib.contrib.model.gbdt.LGBModel'
    checkpoint = output / 'model.txt'
    booster.save_model(str(checkpoint))
    return predict, checkpoint, history, int(booster.best_iteration), implementation


def _aligned(prediction, frame):
    index = pd.MultiIndex.from_arrays([pd.to_datetime(frame.date), frame.symbol],
                                    names=['datetime', 'instrument'])
    return prediction.reindex(index).to_numpy(dtype=float)


def run_model(bundle, protocol, framework, model, seed, output, *, roles=None):
    """Fit one arm and write identity-bound checkpoints, predictions and summary.

    Python allocation peak excludes native allocations; CPU seconds are process
    CPU time, not wall time. Historical signal dates never imply live availability.
    """
    if framework not in ('fl', 'qlib') or model not in ('factor_score', 'ridge', 'lightgbm'):
        raise ValueError('Unknown framework or model')
    if isinstance(protocol, (str, Path)):
        protocol = json.loads(Path(protocol).read_text(encoding='utf-8'))
    if (protocol['status'] != 'IMPLEMENTATION_FROZEN_FINANCIAL_PENDING' or
            protocol['admission']['implementation_test'] != 'FROZEN_2026_12_04_BEFORE_NEW_TEST_EXECUTION'):
        raise ValueError('Frozen implementation admission required')
    if isinstance(seed, bool) or not isinstance(seed, int) or seed not in protocol['seeds']:
        raise ValueError('Seed must belong to the frozen protocol')
    selected = tuple(ROLES if roles is None else roles)
    if not selected or len(set(selected)) != len(selected) or not set(selected) <= set(ROLES):
        raise ValueError('Prediction roles must be unique train/valid/test names')
    manifest, frames = read_bundle(bundle)
    features = manifest['features']
    if features != protocol['features']:
        raise ValueError('Bundle feature order differs from protocol')
    protocol_id = json_hash(protocol)
    if manifest['identity']['protocol_id'] != protocol_id:
        raise ValueError('Bundle protocol identity differs from supplied protocol')
    for role, frame in frames.items():
        if not np.isfinite(frame[features].to_numpy()).all() or not frame.sample_weight.eq(1.0).all():
            raise ValueError('Finite external matrices and uniform-one weights required')
        if role != 'test' and not np.isfinite(frame.label).all():
            raise ValueError('Finite fitting labels required')
    root = Path(output)
    packages = ['numpy', 'pandas', 'scikit-learn']
    if model == 'lightgbm':
        packages.append('lightgbm')
    if framework == 'qlib':
        packages.append('pyqlib')
    environment = dict(python=sys.version, executable=sys.executable, platform=platform.platform(),
                       packages={name: version(name) for name in packages})
    identity = dict(bundle_id=manifest['bundle_id'], protocol_id=protocol_id,
                    framework=framework, model=model, seed=seed, roles=list(selected),
                    source=manifest['identity'], worker_source=file_hash(Path(__file__)),
                    environment=environment)
    source_root = Path(__file__).resolve().parents[2]
    model_sources = []
    if framework == 'fl':
        model_sources = ['models/base.py', 'models/' + model + '.py']
        if model == 'lightgbm':
            model_sources.extend(['models/tree_compute.py', 'compute/__init__.py',
                                  'compute/config.py', 'compute/backend.py'])
    identity['factorlab_sources'] = {
        str(path.relative_to(source_root)): file_hash(path)
        for path in [*(source_root / name for name in model_sources),
                     Path(__file__), Path(__file__).with_name('exchange.py'),
                     source_root / 'dataset/identity.py']}
    if framework == 'qlib':
        import qlib
        qlib_root = Path(qlib.__file__).parent
        identity['qlib_sources'] = {
            name: file_hash(qlib_root / name) for name in
            ('contrib/model/linear.py', 'contrib/model/gbdt.py', 'data/dataset/handler.py')}
    model_id = json_hash(identity)
    if root.exists():
        cached = json.loads((root / 'result.json').read_text(encoding='utf-8'))
        payload = {key: value for key, value in cached.items() if key != 'result_id'}
        if cached['model_id'] != model_id or cached['result_id'] != json_hash(payload):
            raise ValueError('Existing worker result identity mismatch')
        for artifact in [cached['checkpoint'], cached['combined_predictions'], *cached['predictions'].values()]:
            if file_hash(root / artifact['path']) != artifact['sha256']:
                raise ValueError('Existing worker artifact identity mismatch')
        return cached
    root.mkdir(parents=True, exist_ok=False)
    started_at = _utc()
    cpu_start, wall_start = process_time(), perf_counter()
    tracemalloc.start()
    try:
        predict, checkpoint, history, best_iteration, implementation = _fit(
            frames, features, protocol, framework, model, seed, root)
        training_seconds = perf_counter() - wall_start
        trained_at = _utc()
        artifact_id = file_hash(checkpoint)
        predictions, mse, inference = {}, {}, {}
        receipts = []
        for role in selected:
            frame = frames[role]
            started = perf_counter()
            scores = np.asarray(predict(role), dtype=float)
            inference[role] = perf_counter() - started
            available_at = _utc()
            receipt = prediction_receipt(
                frame, scores, model_id=model_id, artifact_id=artifact_id,
                bundle_id=manifest['bundle_id'], feature_id=manifest['identity']['feature_id'],
                training_cutoff=manifest['partitions']['train']['end'],
                training_completed_at=trained_at, prediction_available_at=available_at,
                prediction_at=frame.date.to_numpy(), role=role)
            receipt['label'] = frame.label.to_numpy()
            receipt['economic_label'] = frame.economic_label.to_numpy()
            receipts.append(receipt)
            name = role + '_predictions.csv'
            receipt.to_csv(root / name, index=False, lineterminator='\n')
            predictions[role] = dict(path=name, sha256=file_hash(root / name), rows=len(frame))
            finite = np.isfinite(frame.label.to_numpy()) & np.isfinite(scores)
            mse[role] = float(np.mean((scores[finite] - frame.label.to_numpy()[finite]) ** 2)) if finite.any() else None
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    pd.concat(receipts, ignore_index=True).to_csv(root / 'predictions.csv', index=False, lineterminator='\n')
    summary = dict(schema_version=1, model_id=model_id, identity=identity,
                   qualification=QUALIFICATION, implementation=implementation,
                   started_at=started_at, trained_at=trained_at, completed_at=_utc(),
                   training_seconds=training_seconds, inference_seconds=inference,
                   process_cpu_seconds=process_time() - cpu_start,
                   peak_python_allocation_bytes=peak, mse=mse, evals_history=history,
                   best_iteration=best_iteration, checkpoint=dict(path=checkpoint.name, sha256=artifact_id),
                   predictions=predictions,
                   combined_predictions=dict(path='predictions.csv', sha256=file_hash(root / 'predictions.csv')))
    summary['result_id'] = json_hash(summary)
    (root / 'result.json').write_text(json.dumps(summary, indent=2, allow_nan=False), encoding='utf-8')
    return summary
