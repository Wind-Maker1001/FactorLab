"""Prospective research nodes on the existing model maintenance lifecycle."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile

from factorlab.dataset.identity import file_hash
from factorlab.experiments.maintenance import NotReady, Work, encode, identity, instant
from factorlab.experiments import maintenance_models as models
from factorlab.experiments.maintenance_model_delivery import PredictionPublishHandler, _receipt, _valid


def _read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _immutable(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.prospective-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(encode(value))
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            if _read(path) != value:
                raise ValueError('Conflicting immutable prospective evidence')
    finally:
        Path(temporary).unlink()


def _now():
    return datetime.now(timezone.utc)


def _observation(context):
    name = context['node']['parameters']['model']
    return name, context['configuration']['observation'][name]


def _protocol(observation, period):
    from factorlab.forward.prospective import load_contract
    paths = observation['protocol_path']
    return load_contract(paths[period] if isinstance(paths, dict) else paths)


class IncrementalSupplyHandler:
    """Commit the existing collector's immutable output through DataVersionStore."""
    def prepare(self, context):
        name, observation = _observation(context)
        binding = observation['updates'].get(context['period'])
        if binding is None:
            raise NotReady('incremental_source_not_supplied')
        root = Path(binding['normalized_root']).resolve()
        qualification_path = root / 'qualification_manifest.json'
        if not qualification_path.is_file():
            raise NotReady('incremental_source_not_supplied')
        qualification = _read(qualification_path)
        files = [qualification_path]
        for symbol in qualification['symbols']:
            if Path(symbol).name != symbol:
                raise ValueError('Invalid supply symbol')
            files.extend(root / symbol / (dataset + '.parquet')
                         for dataset in qualification.get('datasets', ['bars_1h', 'funding']))
            rules = root / symbol / 'current_rules.json'
            if rules.is_file():
                files.append(rules)
        receipts = Path(qualification.get('receipt_root', root / 'receipts'))
        acquired = []
        for path in sorted((receipts / 'requests').glob('*.json')):
            files.append(path)
            receipt = _read(path)
            if receipt.get('acquired_at'):
                acquired.append(instant(receipt['acquired_at']))
            if receipt.get('raw_path'):
                files.append(receipts / receipt['raw_path'])
        if acquired and max(acquired) > instant(context['now']):
            raise NotReady('source_acquisition_not_available')
        return Work({str(path): file_hash(path) for path in files},
                    dict(root=str(Path(binding['root']).resolve()), parent=binding.get('parent'),
                         acquired_at=max(acquired).isoformat() if acquired else None),
                    dict(normalized_root=str(root)))

    def recover(self, work, directory, operation):
        path = directory / 'supply.json'
        if not path.is_file():
            return None
        receipt = _read(path)
        if receipt['operation'] != operation or receipt['work_id'] != identity(dict(inputs=work.inputs, parameters=work.parameters)):
            raise ValueError('Recovered supply identity differs')
        from factorlab.research.data_versions import DataVersionStore
        manifest = DataVersionStore(work.parameters['root']).manifest(receipt['version'])
        if identity(manifest) != receipt['manifest_id']:
            raise ValueError('Published supply manifest changed')
        return receipt

    def execute(self, work, directory, operation):
        from factorlab.research.data_versions import DataVersionStore
        for path, expected in work.inputs.items():
            if file_hash(path) != expected:
                raise ValueError('Acquired source changed before version commit')
        manifest = DataVersionStore(work.parameters['root']).update(
            work.payload['normalized_root'], parent=work.parameters['parent'])
        result = dict(operation=operation, work_id=identity(dict(inputs=work.inputs, parameters=work.parameters)),
                      version=manifest['version_id'], manifest_id=identity(manifest),
                      acquired_at=work.parameters['acquired_at'], change_kind=manifest['change_kind'],
                      changed_from=manifest['changed_from'])
        _immutable(directory / 'supply.json', result)
        return result


class VersionedInputHandler(models.InputHandler):
    """Bind prepared features to the exact P21-01 partitions they consumed."""
    def prepare(self, context):
        work = super().prepare(context)
        if context['node']['parameters']['stage'] != 'infer':
            return work
        name = context['node']['parameters']['model']
        observation = context['configuration'].get('observation', {}).get(name)
        if observation is None:
            return work
        protocol = _protocol(observation, context['period'])
        definition = work.payload['definition']
        for field in ('model_id', 'artifact_id', 'feature_id'):
            if definition['provenance'][field] != protocol[field]:
                raise ValueError('Inference differs from frozen observation ' + field)
        if identity(definition['model_spec']['parameters']) != protocol['parameter_id']:
            raise ValueError('Inference parameters differ from frozen observation')
        if definition['provenance'].get('preprocessor_id', 'NONE') != protocol['preprocessor_id']:
            raise ValueError('Inference preprocessing differs from frozen observation')
        for field in ('model_valid_until', 'prediction_valid_until'):
            if instant(work.parameters[field]) > instant(protocol[field]):
                raise ValueError('Snapshot extends frozen observation validity')
        supply = observation.get('supply', {}).get(context['period'])
        sources = []
        if supply is not None:
            if supply['version'] not in {source['version'] for source in protocol['data_sources']}:
                raise ValueError('Incremental version differs from frozen observation sources')
            from factorlab.research.data_versions import DataVersionStore
            store = DataVersionStore(supply['root'])
            manifest = store.manifest(supply['version'])
            if observation.get('updates'):
                committed = context['dependencies'][name + '_supply']
                if committed['version'] != supply['version']:
                    raise ValueError('Prepared features differ from committed incremental version')
            expected = work.payload['definition']['source_versions']
            if supply['version'] not in expected:
                raise ValueError('Feature input does not bind supplied data version')
            for key in supply['partitions']:
                part = manifest['partitions'][key]
                if expected[supply['version']].get(key) != part['sha256']:
                    raise ValueError('Prepared feature partition identity differs')
                sources.append(dict(path=str((store.root / part['path']).resolve()), sha256=part['sha256']))
        return Work(dict(work.inputs, prospective_protocol=identity(protocol)),
                    dict(work.parameters, prospective_protocol=protocol, source_partitions=sources), work.payload)

    def execute(self, work, directory, operation):
        # Protocol identity is not a relative model input filename.
        for source in work.parameters.get('source_partitions', []):
            if file_hash(source['path']) != source['sha256']:
                raise ValueError('Consumed data partition changed')
        inputs = {key: value for key, value in work.inputs.items() if key != 'prospective_protocol'}
        model_work = Work(inputs, work.parameters, work.payload)
        return super().execute(model_work, directory, operation)

    def recover(self, work, directory, operation):
        receipt = super().recover(work, directory, operation)
        if receipt is None:
            return None
        expected = {key: value for key, value in work.inputs.items() if key != 'prospective_protocol'}
        if receipt['operation'] != operation or receipt['hashes'] != expected:
            raise ValueError('Recovered prospective input identity differs')
        for key, value in work.parameters.items():
            if receipt[key] != value:
                raise ValueError('Recovered prospective input contract differs')
        return receipt


class ProspectiveInferenceInputsHandler(models.InferenceInputsHandler):
    def prepare(self, context):
        work = super().prepare(context)
        source = work.payload['source']
        if 'prospective_protocol' not in source:
            return work
        protocol = source['prospective_protocol']
        if work.parameters['definition']['provenance']['artifact_id'] != protocol['artifact_id']:
            raise ValueError('Reloaded checkpoint differs from frozen observation artifact')
        return work


class ProspectivePublishHandler(PredictionPublishHandler):
    """Retain a conservative actual publication clock beyond prediction expiry."""
    def recover(self, work, directory, operation):
        target = self._path(operation)
        audit_path = target.parent / 'publication.json'
        if not target.is_file():
            return None
        _receipt(target, work.inputs['receipt_id'])
        if not audit_path.is_file():
            verified = instant(self.clock())
            # A crash before the audit clock can only move this bound later.
            audit = dict(operation=operation, **work.inputs, receipt_path=str(target),
                         prediction_sha256=file_hash(target), published_at=verified.isoformat(),
                         publication_clock='FIRST_DURABLE_VERIFICATION_UPPER_BOUND',
                         valid_at_publication=(verified < instant(work.inputs['model_valid_until'])
                                               and verified < instant(work.inputs['prediction_valid_until'])))
            _immutable(audit_path, audit)
        audit = _read(audit_path)
        if (audit['operation'] != operation or any(audit[key] != value for key, value in work.inputs.items())
                or file_hash(target) != audit['prediction_sha256']):
            raise ValueError('Published evidence identity differs')
        return dict(audit, status='published', publication_path=str(audit_path),
                    publication_sha256=file_hash(audit_path))

    def execute(self, work, directory, operation):
        recovered = self.recover(work, directory, operation)
        if recovered is not None:
            return recovered
        _valid(work, self.clock)
        return super().execute(work, directory, operation)


class ExistingPredictionHandler:
    """Attach an already published immutable receipt without republishing it."""
    def prepare(self, context):
        name = context['node']['parameters']['model']
        binding = context['configuration']['observed_predictions'][name][context['period']]
        work = Work(dict(prediction=binding['prediction_sha256'],
                         publication=binding['publication_sha256']), dict(binding), {})
        self.recover(work, None, None)
        return work

    def recover(self, work, directory, operation):
        binding = work.parameters
        if file_hash(binding['receipt_path']) != work.inputs['prediction']:
            raise ValueError('Observed prediction changed')
        if file_hash(binding['publication_path']) != work.inputs['publication']:
            raise ValueError('Observed publication changed')
        audit = _read(binding['publication_path'])
        if any(binding[key] != value for key, value in audit.items()):
            raise ValueError('Observed publication identity differs')
        _receipt(Path(binding['receipt_path']), binding['receipt_id'])
        return binding

    def execute(self, work, directory, operation):
        return self.recover(work, directory, operation)


class MaturePredictionHandler:
    """Each prediction has a distinct durable evaluation job, not a polling service."""
    def prepare(self, context):
        import pandas as pd
        from factorlab.models.receipts import PredictionReceipt
        name, observation = _observation(context)
        publication = context['dependencies'][name + '_publish']
        path = Path(publication['receipt_path'])
        receipt = PredictionReceipt.load(path, expected_id=publication['receipt_id'])
        binding = observation['labels'].get(context['period'])
        if binding is None:
            raise NotReady('labels_not_supplied')
        binding = dict(path=binding) if isinstance(binding, str) else binding
        now = instant(context['now'])
        if binding.get('matures_at') and instant(binding['matures_at']) > now:
            raise NotReady('labels_not_mature')
        label_path = Path(binding['path'])
        if not label_path.is_file():
            raise NotReady('labels_not_supplied')
        labels = pd.read_parquet(label_path)
        required = {'date', 'symbol', 'label', 'label_exit', 'available_at'}
        if not required <= set(labels):
            raise ValueError('Complete label time contract required')
        labels = labels.copy()
        labels['date'] = pd.to_datetime(labels.date)
        if labels.duplicated(['date', 'symbol']).any():
            raise ValueError('Label vintage requires unique prediction keys')
        targets = receipt.predictions[['date', 'symbol']]
        target_labels = targets.merge(labels, on=['date', 'symbol'], how='left', validate='one_to_one')
        exits = pd.to_datetime(target_labels.label_exit, utc=True)
        available = pd.to_datetime(target_labels.available_at, utc=True)
        if (available < exits).any():
            raise ValueError('Label availability precedes exit')
        pending = target_labels.label.isna() | exits.isna() | available.isna() | (exits > now) | (available > now)
        deadline = binding.get('deadline')
        if pending.any() and (deadline is None or now < instant(deadline)):
            raise NotReady('labels_not_mature')
        cutoff = (instant(deadline) if pending.any() else
                  max(exits.max().to_pydatetime(), available.max().to_pydatetime()))
        if binding.get('matures_at'):
            cutoff = max(cutoff, instant(binding['matures_at']))
        protocol = _protocol(observation, context['period'])
        for field in ('model_id', 'artifact_id', 'feature_id'):
            if getattr(receipt.provenance, field) != protocol[field]:
                raise ValueError('Prediction differs from frozen observation ' + field)
        if (receipt.provenance.preprocessor_id or 'NONE') != protocol['preprocessor_id']:
            raise ValueError('Prediction preprocessing differs from frozen observation')
        evaluation = dict(protocol['evaluation']['prediction_arguments'])
        if observation['evaluation'] != evaluation:
            raise ValueError('Evaluation differs from frozen observation specification')
        return Work(dict(prediction=file_hash(path), labels=file_hash(label_path),
                         publication=publication['publication_sha256'], protocol=identity(protocol)),
                    dict(protocol=protocol, evaluation=evaluation, as_of=cutoff.isoformat(),
                         pending_labels=int(pending.sum()), publication=publication),
                    dict(prediction=str(path.resolve()), labels=str(label_path.resolve())))

    def recover(self, work, directory, operation):
        target = directory / 'evaluation-receipt.json'
        if not target.is_file():
            return None
        receipt = _read(target)
        if receipt['operation'] != operation or receipt['work_id'] != identity(dict(inputs=work.inputs, parameters=work.parameters)):
            raise ValueError('Recovered evaluation identity differs')
        for name, expected in receipt['artifacts'].items():
            if file_hash(directory / name) != expected:
                raise ValueError('Completed evaluation changed')
        return receipt

    def execute(self, work, directory, operation):
        import pandas as pd
        from factorlab.models.receipts import PredictionReceipt
        from factorlab.research.model_drift.predictions import evaluate_predictions
        for name in ('prediction', 'labels'):
            if file_hash(work.payload[name]) != work.inputs[name]:
                raise ValueError('Frozen evaluation input changed')
        prediction = PredictionReceipt.load(work.payload['prediction'],
                                            expected_id=work.parameters['publication']['receipt_id'])
        labels = pd.read_parquet(work.payload['labels'])
        report = evaluate_predictions(prediction, labels, as_of=work.parameters['as_of'],
                                      **work.parameters['evaluation'])
        report.update(pending_labels=work.parameters['pending_labels'],
                      protocol_id=work.inputs['protocol'], publication=work.parameters['publication'],
                      inference='DESCRIPTIVE_ONLY', automatic_actions=False)
        _immutable(directory / 'evaluation.json', report)
        result = dict(operation=operation, work_id=identity(dict(inputs=work.inputs, parameters=work.parameters)),
                      artifacts={'evaluation.json': file_hash(directory / 'evaluation.json')}, report=report)
        _immutable(directory / 'evaluation-receipt.json', result)
        return result


def register(registry, *, dispatch=None, publication_root=None, clock=_now):
    models.register(registry, dispatch=dispatch)
    registry.handlers['model_inputs', '1'] = VersionedInputHandler()
    registry.handlers['model_inference_inputs', '1'] = ProspectiveInferenceInputsHandler()
    registry.register('model_publish', '1', ProspectivePublishHandler(publication_root, clock=clock))
    registry.register('prospective_supply', '1', IncrementalSupplyHandler())
    registry.register('prospective_mature', '1', MaturePredictionHandler())
    registry.register('prospective_existing', '1', ExistingPredictionHandler())


def build_contract(configuration):
    config = dict(configuration)
    if config.get('consumers'):
        raise ValueError('Prospective research does not activate deployment consumers')
    contract = models.build_contract(config)
    nodes = []
    for node in contract['nodes']:
        name = node['parameters'].get('model')
        observation = config['observation'].get(name, {})
        if node['handler'] == 'model_inputs' and node['parameters']['stage'] == 'infer' and observation.get('updates'):
            if not observation.get('supply'):
                raise ValueError('Incremental update requires explicit prepared feature version binding')
            dependency = name + '_supply'
            nodes.append(dict(id=dependency, handler='prospective_supply', version='1', depends_on=[],
                              parameters=dict(model=name), resources=config['node_resources'], retry=config['retry']))
            node['depends_on'].append(dependency)
        nodes.append(node)
    contract['nodes'] = nodes
    for name, observation in config['observation'].items():
        if name in config.get('observed_predictions', {}):
            contract['nodes'].append(dict(id=name + '_publish', handler='prospective_existing', version='1',
                depends_on=[], parameters=dict(model=name), resources=config['node_resources'], retry=config['retry']))
            contract['nodes'].append(dict(id=name + '_evaluate', handler='prospective_mature', version='1',
                depends_on=[name + '_publish'], parameters=dict(model=name),
                resources=config['node_resources'], retry=config['retry']))
            continue
        if name not in config['models']:
            raise ValueError('Observation requires a declared frozen model')
        for suffix, handler, dependency in (('_publish', 'model_publish', name),
                                             ('_evaluate', 'prospective_mature', name + '_publish')):
            contract['nodes'].append(dict(id=name + suffix, handler=handler, version='1',
                depends_on=[dependency], parameters=dict(model=name, dependency=dependency),
                resources=observation.get('resources', config['node_resources']), retry=config['retry']))
    return contract


def provider(registry, configuration):
    register(registry, publication_root=configuration['publication_root'])
    return build_contract(configuration)
