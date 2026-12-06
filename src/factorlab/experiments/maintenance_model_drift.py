"""Read-only model diagnostic maintenance over immutable observation snapshots."""
import json
from pathlib import Path

from factorlab.dataset.identity import file_hash
from factorlab.experiments.maintenance import NotReady, Work, encode, identity, instant
from factorlab.experiments.model_drift_workloads import admission_bytes, validate_inputs, run_model_drift
from factorlab.experiments.research_tasks import input_path


def _read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


class ModelDriftHandler:
    def prepare(self, context):
        name = context['node']['parameters']['diagnostic']
        config = context['configuration']['diagnostics'][name]
        source = config['snapshots'].get(context['period'])
        if source is None or not Path(source).is_file():
            raise NotReady('missing_diagnostic_snapshot')
        source = Path(source).resolve()
        snapshot = _read(source)
        if instant(snapshot['available_at']) > instant(context['now']):
            raise NotReady('diagnostic_snapshot_not_available')
        if instant(snapshot['knowledge_cutoff']) > instant(context['knowledge_cutoff']):
            raise ValueError('Diagnostic vintage follows maintenance knowledge cutoff')
        inputs = {key: input_path(source.parent, value) for key, value in snapshot['inputs'].items()}
        definition, _ = validate_inputs(inputs)
        if admission_bytes(inputs) > context['node']['resources']['memory_mb'] * 1024**2:
            raise ValueError('Model drift study memory exceeds maintenance node budget')
        if instant(definition['as_of']) > instant(snapshot['knowledge_cutoff']):
            raise ValueError('Diagnostic as_of follows snapshot knowledge cutoff')
        hashes = {key: file_hash(path) for key, path in inputs.items()}
        parameters = dict(as_of=definition['as_of'], protocol=definition['protocol'],
                          qualification=definition['qualification'], mode=definition['mode'],
                          knowledge_cutoff=snapshot['knowledge_cutoff'],
                          previous_evidence_id=snapshot.get('previous_evidence_id'))
        return Work(hashes, parameters, dict(paths={key: str(path) for key, path in inputs.items()}))

    @staticmethod
    def _inputs(work):
        inputs = {key: Path(path) for key, path in work.payload['paths'].items()}
        if set(inputs) != set(work.inputs) or any(file_hash(inputs[key]) != expected
                                                for key, expected in work.inputs.items()):
            raise ValueError('Frozen diagnostic input changed')
        return inputs

    def recover(self, work, directory, operation):
        self._inputs(work)
        path = directory / 'diagnostic-receipt.json'
        if not path.is_file():
            return None
        receipt = _read(path)
        if (receipt['operation'] != operation or receipt['work_identity'] != identity(
                dict(inputs=work.inputs, parameters=work.parameters))):
            raise ValueError('Recovered diagnostic computation identity differs')
        if set(receipt['artifacts']) != {'definition.json', 'study.json'}:
            raise ValueError('Incomplete recovered diagnostic artifacts')
        for relative, expected in receipt['artifacts'].items():
            if file_hash(input_path(directory, relative)) != expected:
                raise ValueError('Recovered diagnostic artifact changed')
        return receipt

    def execute(self, work, directory, operation):
        inputs = self._inputs(work)
        report = run_model_drift(inputs, directory)
        artifacts = {name: file_hash(directory / name) for name in ('definition.json', 'study.json')}
        receipt = dict(operation=operation, work_identity=identity(dict(inputs=work.inputs,
            parameters=work.parameters)), artifacts=artifacts, report=report,
            input_root=str(directory.resolve()), automatic_actions=False)
        temporary = directory / 'diagnostic-receipt.tmp'
        temporary.write_text(encode(receipt), encoding='utf-8')
        temporary.replace(directory / 'diagnostic-receipt.json')
        return receipt
