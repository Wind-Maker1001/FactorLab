"""Registered model maintenance over frozen research inputs and prediction receipts."""
from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
import shutil

from factorlab.dataset.identity import file_hash
from factorlab.experiments.lifecycle import artifact_receipt
from factorlab.experiments.maintenance import NotReady, Work, encode, identity, instant
from factorlab.experiments.maintenance_research import ResearchHandler
from factorlab.experiments.research_tasks import input_path


def _read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _write(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(encode(value), encoding='utf-8')
    temporary.replace(path)


def model_calendar(trigger, start, now):
    """Explicit exchange-calendar cycles; no inferred sessions or data substitution."""
    return [row for row in trigger['periods'] if start <= instant(row['due_at']) <= now]


class InputHandler:
    def prepare(self, context):
        parameters = context['node']['parameters']
        model = context['configuration']['models'][parameters['model']]
        source = model['snapshots'].get(context['period'])
        if source is None or not Path(source).is_file():
            raise NotReady('missing_model_inputs')
        path = Path(source).resolve()
        snapshot = _read(path)
        if instant(snapshot['available_at']) > instant(context['now']):
            raise NotReady('model_inputs_not_available')
        if instant(snapshot['knowledge_cutoff']) > instant(context['knowledge_cutoff']):
            raise ValueError('Input vintage follows maintenance knowledge cutoff')
        stage = parameters['stage']
        binding = snapshot[stage]
        hashes = {relative: file_hash(input_path(path.parent, relative))
                  for relative in binding['inputs'].values()}
        definition = _read(input_path(path.parent, binding['inputs']['definition']))
        if stage == 'train' and definition['decision_cutoff'] != snapshot['training_cutoff']:
            raise ValueError('Training window differs from frozen maintenance cutoff')
        # Account bindings and cycle timestamps cannot change a training computation.
        contract = dict(stage=stage, inputs=binding['inputs'])
        if stage == 'infer':
            contract.update(model_valid_until=snapshot['model_valid_until'],
                            prediction_valid_until=snapshot['prediction_valid_until'])
        else:
            contract['freeze'] = snapshot['freeze']
            contract['model_valid_until'] = snapshot['model_valid_until']
        return Work(hashes, contract, dict(input_root=str(path.parent), definition=definition))

    def recover(self, work, directory, operation):
        path = directory / 'inputs.json'
        if path.is_file():
            return _read(path)
        return None

    def execute(self, work, directory, operation):
        root = Path(work.payload['input_root'])
        for relative, expected in work.inputs.items():
            if file_hash(input_path(root, relative)) != expected:
                raise ValueError('Frozen model input changed: ' + relative)
        receipt = dict(operation=operation, input_root=str(root), hashes=work.inputs,
                       definition=work.payload['definition'], **work.parameters)
        _write(directory / 'inputs.json', receipt)
        return receipt


def _research_work(context, stage):
    frozen = context['dependencies'][context['node']['parameters']['dependency']]
    config = context['configuration']
    parameters = dict(stage=stage)
    outputs = (['checkpoint.npz', 'training.json'] if stage == 'train' else
               ['prediction.json', 'contributions.parquet', 'coverage.parquet'] if stage == 'fuse' else
               ['prediction.json'])
    task = dict(id=stage, entry='model_lifecycle', parameters=parameters,
                inputs=frozen['inputs'], device='cpu',
                memory_budget_mb=context['node']['resources']['memory_mb'],
                gpu_memory_limit_mb=None, timeout_seconds=config['timeout_seconds'], outputs=outputs)
    manifest = dict(schema_version=1, commit=config['commit'],
                    timeout_seconds=config['timeout_seconds'], budget_cu=0, tasks=[task])
    return Work(frozen['hashes'], dict(commit=config['commit'], stage=stage),
                dict(manifest=manifest, input_root=frozen['input_root']))


class TrainHandler(ResearchHandler):
    def __init__(self, *, dispatch=None):
        super().__init__(self._prepare, dispatch=dispatch)

    def _prepare(self, context):
        frozen = context['dependencies'][context['node']['parameters']['dependency']]
        if frozen['definition']['model_spec']['model_id'] == 'factor_score':
            raise ValueError('FactorScore requires model.kind=factor_score and fixed initialization')
        if 'checkpoint' not in frozen['inputs']:
            return _research_work(context, 'train')
        if set(frozen['inputs']) != {'definition', 'checkpoint', 'training'}:
            raise ValueError('Existing model requires definition, checkpoint and original training evidence')
        return Work(frozen['hashes'], dict(existing_checkpoint=True),
                    dict(input_root=frozen['input_root'], inputs=frozen['inputs']))

    def recover(self, work, directory, operation):
        if not work.parameters.get('existing_checkpoint'):
            return super().recover(work, directory, operation)
        root = Path(work.payload['input_root'])
        for relative, expected in work.inputs.items():
            if file_hash(input_path(root, relative)) != expected:
                raise ValueError('Existing checkpoint evidence changed')
        paths = work.payload['inputs']
        return dict(operation=operation, reused_checkpoint=True, artifacts={
            'train/checkpoint.npz': artifact_receipt(input_path(root, paths['checkpoint'])),
            'train/training.json': artifact_receipt(input_path(root, paths['training']))})

    def execute(self, work, directory, operation):
        if work.parameters.get('existing_checkpoint'):
            return self.recover(work, directory, operation)
        return super().execute(work, directory, operation)


class FixedModelHandler:
    def prepare(self, context):
        frozen = context['dependencies'][context['node']['parameters']['dependency']]
        definition = frozen['definition']
        if definition['model_spec']['model_id'] != 'factor_score':
            raise ValueError('Fixed initialization requires FactorScore ModelSpec')
        return Work(dict(definition=identity(definition)), {}, dict(definition=definition))

    def recover(self, work, directory, operation):
        path = directory / 'initialization.json'
        if not path.is_file():
            return None
        return dict(operation=operation, artifacts={
            'train/checkpoint.npz': artifact_receipt(directory / 'checkpoint.npz'),
            'train/training.json': artifact_receipt(path)})

    def execute(self, work, directory, operation):
        from datetime import datetime, timezone
        from tempfile import TemporaryDirectory
        from factorlab.models.factory import FeatureRef, ModelSpec, create_model, validate_spec
        from factorlab.experiments.model_lifecycle_tasks import pack_checkpoint
        raw = dict(work.payload['definition']['model_spec'])
        raw['features'] = tuple(FeatureRef(**ref) for ref in raw['features'])
        model = create_model(validate_spec(ModelSpec(**raw))).initialize()
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / 'checkpoint'
            model.save(path)
            digest = pack_checkpoint(path, directory / 'checkpoint.npz')
        _write(directory / 'initialization.json', dict(
            schema='FACTORLAB_FIXED_MODEL_INITIALIZATION_V1', checkpoint_sha256=digest,
            initialized_at=datetime.now(timezone.utc).isoformat()))
        return self.recover(work, directory, operation)


class FreezeHandler:
    def prepare(self, context):
        parameters = context['node']['parameters']
        inputs = context['dependencies'][parameters['inputs']]
        result = context['dependencies'][parameters['train']]
        artifacts = result['artifacts']
        checkpoint = artifacts['train/checkpoint.npz']
        training = artifacts['train/training.json']
        return Work(dict(checkpoint=checkpoint['sha256'], training=training['sha256']),
                    dict(freeze=inputs['freeze'], model_valid_until=inputs['model_valid_until'],
                         commit=context['configuration']['commit']),
                    dict(checkpoint=checkpoint['path'], training=training['path'],
                         definition=inputs['definition']))

    def recover(self, work, directory, operation):
        from factorlab.forward.model_bundle import load_model_bundle
        bundle = directory / 'bundles' / work.parameters['freeze']['model_name'] / operation
        if not bundle.is_dir():
            return None
        loaded = load_model_bundle(bundle)
        training = _read(work.payload['training'])
        return dict(operation=operation, bundle_path=str(bundle.resolve()),
                    bundle_id=loaded.metadata['content_sha256'],
                    artifact_available_at=loaded.metadata['frozen_at'],
                    model_valid_until=work.parameters['model_valid_until'],
                    checkpoint=artifact_receipt(work.payload['checkpoint']), training=training,
                    definition=work.payload['definition'])

    def execute(self, work, directory, operation):
        from factorlab.experiments.model_lifecycle_tasks import load_checkpoint
        from factorlab.forward.model_bundle import freeze_trained_model, save_model_bundle
        for key in ('checkpoint', 'training'):
            if file_hash(work.payload[key]) != work.inputs[key]:
                raise ValueError('Completed training artifact changed')
        training = _read(work.payload['training'])
        definition = work.payload['definition']
        model = load_checkpoint(Path(work.payload['checkpoint']), definition['model_spec'],
                                expected_sha256=training['checkpoint_sha256'], trusted_checkpoint=True)
        audit = work.parameters['freeze']
        arguments = {key: value for key, value in audit.items() if key != 'universe_version'}
        if definition['model_spec']['model_id'] == 'gru':
            from factorlab.models.factory import DEFAULT_CATALOG, FeatureRef, ModelSpec
            raw = dict(definition['model_spec'])
            raw['features'] = tuple(FeatureRef(**ref) for ref in raw['features'])
            spec = ModelSpec(**raw)
            arguments['requirement'] = DEFAULT_CATALOG.resolve(spec.model_id, spec.implementation_version).requirements(spec)
        fitted = freeze_trained_model(model, **arguments)
        save_model_bundle(fitted, directory / 'bundles', model_version=operation,
                          source_dataset_sha256=definition['input_sha256']['data'],
                          source_sha256=work.inputs['checkpoint'],
                          universe_version=audit['universe_version'],
                          research_contract_sha256=identity(definition), git_commit=work.parameters['commit'])
        return self.recover(work, directory, operation)


class InferenceInputsHandler:
    def prepare(self, context):
        parameters = context['node']['parameters']
        source = context['dependencies'][parameters['inputs']]
        model = context['dependencies'][parameters['model']]
        if instant(source['model_valid_until']) != instant(model['model_valid_until']):
            raise ValueError('Inference cannot renew frozen model validity')
        definition = dict(source['definition'])
        definition['input_sha256'] = dict(definition['input_sha256'], checkpoint=model['checkpoint']['sha256'])
        definition['checkpoint_sha256'] = model['training']['checkpoint_sha256']
        definition['trusted_checkpoint'] = True
        provenance = dict(definition['provenance'])
        evidence = model['training']
        completed = (None if evidence['schema'] == 'FACTORLAB_FIXED_MODEL_INITIALIZATION_V1'
                     else evidence['training_result']['training_completed_at'])
        provenance.update(artifact_id=evidence['checkpoint_sha256'],
                          training_completed_at=completed,
                          artifact_available_at=model['artifact_available_at'])
        definition['provenance'] = provenance
        return Work(dict(source=identity(source['hashes']), checkpoint=model['checkpoint']['sha256']),
                    dict(definition=definition, model_valid_until=source['model_valid_until'],
                         prediction_valid_until=source['prediction_valid_until']),
                    dict(source=source, checkpoint=model['checkpoint']))

    def recover(self, work, directory, operation):
        path = directory / 'inputs.json'
        return _read(path) if path.is_file() else None

    def execute(self, work, directory, operation):
        source = work.payload['source']
        inputs = {}
        # Only small definitions and checkpoint envelopes are staged. The panel
        # remains at its pinned source path and is not materialized a second time.
        root = Path(source['input_root'])
        for name, relative in source['inputs'].items():
            if name == 'definition':
                continue
            original = input_path(root, relative)
            if file_hash(original) != source['hashes'][relative]:
                raise ValueError('Inference input changed')
            inputs[name] = relative
        from factorlab.experiments.maintenance_research import stage_inputs
        root = stage_inputs(root, directory / 'submission', inputs.values())
        definition = work.parameters['definition']
        relative = 'model-infer-' + identity(definition) + '.json'
        target = root / relative
        if target.exists():
            if _read(target) != definition:
                raise ValueError('Conflicting inference definition')
        else:
            _write(target, definition)
        checkpoint_relative = 'checkpoint-' + work.inputs['checkpoint'] + '.npz'
        checkpoint_target = root / checkpoint_relative
        if not checkpoint_target.exists():
            shutil.copyfile(work.payload['checkpoint']['path'], checkpoint_target)
        if file_hash(checkpoint_target) != work.inputs['checkpoint']:
            raise ValueError('Frozen checkpoint envelope changed')
        inputs.update(definition=relative, checkpoint=checkpoint_relative)
        receipt = dict(operation=operation, input_root=str(root), inputs=inputs,
                       hashes={relative: file_hash(input_path(root, relative)) for relative in inputs.values()},
                       model_valid_until=work.parameters['model_valid_until'],
                       prediction_valid_until=work.parameters['prediction_valid_until'])
        _write(directory / 'inputs.json', receipt)
        return receipt


class ReceiptHandler:
    def prepare(self, context):
        p = context['node']['parameters']
        stage = p.get('stage', 'infer')
        result = context['dependencies'][p['prediction']]['artifacts'][stage + '/prediction.json']
        source = context['dependencies'][p['inputs']]
        return Work(dict(prediction=result['sha256']),
                    {key: source[key] for key in ('model_valid_until', 'prediction_valid_until')},
                    dict(path=result['path']))

    def recover(self, work, directory, operation):
        from factorlab.models.receipts import PredictionReceipt
        path = Path(work.payload['path'])
        if file_hash(path) != work.inputs['prediction']:
            raise ValueError('Prediction output changed')
        payload = _read(path)
        receipt = PredictionReceipt.load(path, expected_id=payload['receipt_id'])
        return dict(operation=operation, receipt_path=str(path), receipt_id=receipt.receipt_id,
                    **work.parameters)

    def execute(self, work, directory, operation):
        return self.recover(work, directory, operation)


class FusionInputsHandler:
    def prepare(self, context):
        import pandas as pd
        name = context['node']['parameters']['fusion']
        configuration = context['configuration']['ensembles'][name]
        sources = context['dependencies']
        definition = dict(schema_version=1, ensemble=configuration['definition'],
                          universe_keys=configuration['universes'][context['period']],
                          experiment_id=context['configuration']['id'], window_id=context['period'],
                          receipt_ids={name: source['receipt_id'] for name, source in sources.items()},
                          input_sha256={name: file_hash(source['receipt_path']) for name, source in sources.items()})
        return Work(definition['input_sha256'], dict(definition=definition,
                    model_valid_until=min((source['model_valid_until'] for source in sources.values()), key=instant),
                    prediction_valid_until=min((source['prediction_valid_until'] for source in sources.values()), key=instant)),
                    dict(sources=sources))

    def recover(self, work, directory, operation):
        path = directory / 'inputs.json'
        return _read(path) if path.is_file() else None

    def execute(self, work, directory, operation):
        inputs = dict(definition='definition.json')
        _write(directory / 'definition.json', work.parameters['definition'])
        for name, source in work.payload['sources'].items():
            if file_hash(source['receipt_path']) != work.inputs[name]:
                raise ValueError('Fusion member changed')
            relative = name + '.json'
            shutil.copyfile(source['receipt_path'], directory / relative)
            inputs[name] = relative
        receipt = dict(operation=operation, input_root=str(directory.resolve()), inputs=inputs,
                       hashes={relative: file_hash(directory / relative) for relative in inputs.values()},
                       model_valid_until=work.parameters['model_valid_until'],
                       prediction_valid_until=work.parameters['prediction_valid_until'])
        _write(directory / 'inputs.json', receipt)
        return receipt


def register(registry, *, dispatch=None, consumers=None, publication_root=None):
    registry.calendar('model_cycles', model_calendar)
    from factorlab.experiments.maintenance_model_drift import ModelDriftHandler
    registry.register('model_drift', '1', ModelDriftHandler())
    registry.register('model_inputs', '1', InputHandler())
    registry.register('model_train', '1', TrainHandler(dispatch=dispatch))
    registry.register('model_initialize_fixed', '1', FixedModelHandler())
    registry.register('model_freeze', '1', FreezeHandler())
    registry.register('model_inference_inputs', '1', InferenceInputsHandler())
    registry.register('model_infer', '1', ResearchHandler(lambda c: _research_work(c, 'infer'), dispatch=dispatch))
    registry.register('model_receipt', '1', ReceiptHandler())
    from factorlab.experiments.maintenance_model_selection import ModelSelectionHandler
    class PeriodSelectionHandler(ModelSelectionHandler):
        def prepare(self, context):
            parameters = context['node']['parameters']
            definition = context['configuration']['models'][parameters['model']]['selection'][context['period']]
            bound = dict(context, node=dict(context['node'], parameters=dict(
                definition=definition, prediction_dependency=parameters['prediction_dependency'])))
            return super().prepare(bound)
    registry.register('model_selection', '1', PeriodSelectionHandler())
    registry.register('model_fusion_inputs', '1', FusionInputsHandler())
    registry.register('model_fuse', '1', ResearchHandler(lambda c: _research_work(c, 'fuse'), dispatch=dispatch))
    from factorlab.experiments.maintenance_model_delivery import PredictionConsumerHandler, PredictionPublishHandler
    registry.register('model_consumer', '1', PredictionConsumerHandler(consumers or {}))
    if publication_root is not None:
        registry.register('model_publish', '1', PredictionPublishHandler(publication_root))


def build_contract(config):
    nodes = []
    def node(name, handler, depends=(), parameters=None, resources=None, optional=()):
        nodes.append(dict(id=name, handler=handler, version='1', depends_on=list(depends),
                          optional_depends_on=list(optional),
                          parameters=parameters or {}, resources=resources or config['node_resources'],
                          retry=config['retry']))
    for name, model in config.get('models', {}).items():
        train_inputs, train, freeze = name + '_train_inputs', name + '_train', name + '_model'
        infer_source, infer_inputs, infer = name + '_infer_source', name + '_infer_inputs', name + '_infer'
        node(train_inputs, 'model_inputs', parameters=dict(model=name, stage='train'))
        fixed = model.get('kind') == 'factor_score'
        node(train, 'model_initialize_fixed' if fixed else 'model_train', [train_inputs],
             dict(dependency=train_inputs), None if fixed else model['resources'])
        node(freeze, 'model_freeze', [train_inputs, train], dict(inputs=train_inputs, train=train))
        node(infer_source, 'model_inputs', parameters=dict(model=name, stage='infer'))
        node(infer_inputs, 'model_inference_inputs', [infer_source, freeze], dict(inputs=infer_source, model=freeze))
        node(infer, 'model_infer', [infer_inputs], dict(dependency=infer_inputs), model['resources'])
        receipt = name + '_current' if 'selection' in model else name
        node(receipt, 'model_receipt', [infer, infer_inputs], dict(prediction=infer, inputs=infer_inputs))
        if 'selection' in model:
            node(name, 'model_selection', parameters=dict(model=name, prediction_dependency=receipt),
                 optional=[receipt])
    for name, fusion in config.get('ensembles', {}).items():
        inputs, computation = name + '_inputs', name + '_fuse'
        members = [member['member_id'] for member in fusion['definition']['members']]
        node(inputs, 'model_fusion_inputs', members, dict(fusion=name))
        node(computation, 'model_fuse', [inputs], dict(dependency=inputs), fusion['resources'])
        node(name, 'model_receipt', [computation, inputs], dict(prediction=computation, inputs=inputs, stage='fuse'))
    for name, diagnostic in config.get('diagnostics', {}).items():
        node(name + '_diagnostic', 'model_drift', parameters=dict(diagnostic=name),
             resources=diagnostic.get('resources'))
    published = set()
    for name, consumer in config.get('consumers', {}).items():
        source = consumer['source']
        publication = source + '_publish'
        if source not in published:
            node(publication, 'model_publish', [source], dict(dependency=source))
            published.add(source)
        node(name + '_consume', 'model_consumer', [publication], dict(dependency=publication, consumer=name))
    return dict(schema_version=1, id=config['id'], version=config['version'],
                trigger=dict(kind='calendar', calendar='model_cycles', start=config['start'], periods=config['periods']),
                nodes=nodes, configuration=config)


class PeriodTargetsConsumer:
    def __init__(self, configuration):
        self.configuration = configuration

    def _adapter(self, parameters):
        from factorlab.experiments.maintenance_model_delivery import EnsembleTargetsConsumer
        return EnsembleTargetsConsumer(self.configuration['root'], **parameters)

    def prepare(self, context):
        return self._adapter(self.configuration['periods'][context['period']]).prepare(context)

    def recover(self, work, directory, operation):
        return self._adapter(work.parameters).recover(work, directory, operation)

    def execute(self, work, directory, operation):
        return self._adapter(work.parameters).execute(work, directory, operation)


def provider(registry, configuration):
    consumers = {}
    for name, consumer in configuration.get('consumers', {}).items():
        if consumer['kind'] == 'ensemble_targets':
            consumers[name] = PeriodTargetsConsumer(consumer)
        elif consumer['kind'] != 'inactive':
            raise ValueError('Unsupported model consumer; production Ridge package refresh uses its existing provider')
    register(registry, consumers=consumers, publication_root=configuration.get('publication_root'))
    return build_contract(configuration)
