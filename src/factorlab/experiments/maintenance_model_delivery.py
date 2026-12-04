"""Immutable prediction delivery and isolated import, not strategy activation.

Production hot refresh remains ArtifactRefreshHandler's package/AST contract;
PredictionReceipt is not a compatible Ridge model package. The isolated importer
uses the existing receipt reader and does not imply Forward Test activation.
"""
from __future__ import annotations

import json
from pathlib import Path
import os
import tempfile
from datetime import datetime, timezone


def _valid(work, clock):
    now = instant(clock())
    if now >= instant(work.inputs['model_valid_until']):
        raise NotReady('expired_model')
    if now >= instant(work.inputs['prediction_valid_until']):
        raise NotReady('missing_prediction')


def _now():
    return datetime.now(timezone.utc)

from .maintenance import NotReady, Work, identity, instant


def _receipt(path, expected):
    payload = json.loads(Path(path).read_text(encoding='utf-8'))
    recorded = payload.pop('receipt_id')
    if (payload['schema'] != 'FACTORLAB_PREDICTION_RECEIPT_V1'
            or recorded != expected or identity(payload) != expected):
        raise ValueError('Prediction receipt identity mismatch')
    return dict(payload, receipt_id=recorded)


def _publish(source, target, expected):
    payload = _receipt(source, expected)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=target.parent, prefix='.prediction-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(payload, stream, sort_keys=True, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        # Hard-link publication is atomic and cannot replace another operation.
        os.link(temporary, target)
    finally:
        Path(temporary).unlink()


def _work(context):
    parameters = context['node']['parameters']
    source = context['dependencies'][parameters['dependency']]
    now = instant(context['now'])
    if now >= instant(source['model_valid_until']):
        raise NotReady('expired_model')
    if (now >= instant(source['prediction_valid_until'])
            or not source.get('receipt_path') or not source.get('receipt_id')):
        raise NotReady('missing_prediction')
    path = Path(source['receipt_path']).resolve()
    if not path.is_file():
        raise NotReady('missing_prediction')
    _receipt(path, source['receipt_id'])
    return Work(
        inputs={key: source[key] for key in (
            'receipt_id', 'model_valid_until', 'prediction_valid_until')},
        parameters={}, payload={'receipt_path': str(path)})


class PredictionPublishHandler:
    """Publish a shared lightweight receipt without importing model libraries.

    Node parameters: dependency. Dependency outputs: receipt_path, receipt_id,
    model_valid_until and prediction_valid_until (exclusive UTC boundaries).
    Results preserve those fields and add status and operation. The external
    immutable receipt, rather than a maintenance-local success marker, is the
    recovery authority. The publication root is owned by the caller.
    """

    def __init__(self, root, *, clock=_now):
        self.root = Path(root).resolve()
        self.clock = clock

    def prepare(self, context):
        return _work(context)

    def _path(self, operation):
        return self.root / identity({'operation': operation}) / 'prediction.json'

    def recover(self, work, directory, operation):
        _valid(work, self.clock)
        target = self._path(operation)
        if not target.is_file():
            return None
        _receipt(target, work.inputs['receipt_id'])
        return dict(work.inputs, receipt_path=str(target), status='published', operation=operation)

    def execute(self, work, directory, operation):
        recovered = self.recover(work, directory, operation)
        if recovered is not None:
            return recovered
        _publish(work.payload['receipt_path'], self._path(operation), work.inputs['receipt_id'])
        return self.recover(work, directory, operation)


class ReceiptImportConsumer(PredictionPublishHandler):
    """Import into an isolated receipt-reader workspace, never activate a strategy.

    This adapter exercises PredictionReceipt.load, the existing actual receipt
    consumer. It belongs in research/isolated environments, not production hosts.
    Every recovery verifies the consumed external artifact through that reader.
    """

    def recover(self, work, directory, operation):
        result = super().recover(work, directory, operation)
        if result is None:
            return None
        from factorlab.models.receipts import PredictionReceipt
        receipt = PredictionReceipt.load(result['receipt_path'], expected_id=work.inputs['receipt_id'])
        return dict(result, status='imported', rows=len(receipt.predictions))


class EnsembleTargetsConsumer:
    """Consume scores through the existing ensemble Top-K input adapter.

    Writes actual target holdings for isolated downstream execution; does not
    authorize trading or claim production activation. Calendar and allocation
    settings are explicit frozen consumer configuration, not model identity.
    """

    def __init__(self, root, *, signal_dates, decisions, rolling_definition,
                 expected_universe, top_k=20, rebalance_every=5,
                 minimum_cross_section=1, tie_order='canonical', clock=_now):
        self.root = Path(root).resolve()
        self.clock = clock
        self.configuration = dict(decisions=decisions, rolling_definition=rolling_definition,
            expected_universe=expected_universe, signal_dates=list(signal_dates), top_k=top_k,
            rebalance_every=rebalance_every, minimum_cross_section=minimum_cross_section,
            tie_order=tie_order)

    def prepare(self, context):
        base = _work(context)
        for row in self.configuration['decisions']:
            decision = instant(row['decision_at'])
            if decision >= instant(base.inputs['model_valid_until']):
                raise NotReady('expired_model')
            if decision >= instant(base.inputs['prediction_valid_until']):
                raise NotReady('missing_prediction')
        return Work(inputs=base.inputs, parameters=self.configuration, payload=base.payload)

    def _path(self, operation):
        return self.root / identity({'operation': operation}) / 'targets.json'

    def recover(self, work, directory, operation):
        _valid(work, self.clock)
        target = self._path(operation)
        if not target.is_file():
            return None
        payload = json.loads(target.read_text(encoding='utf-8'))
        recorded = payload.pop('targets_id')
        if (identity(payload) != recorded or payload['operation'] != operation
                or payload['receipt_id'] != work.inputs['receipt_id']
                or payload['configuration'] != work.parameters):
            raise ValueError('Consumed targets identity mismatch')
        return dict(work.inputs, status='targets_constructed', operation=operation,
                    targets_path=str(target), targets_id=recorded, rows=len(payload['targets']))

    def execute(self, work, directory, operation):
        recovered = self.recover(work, directory, operation)
        if recovered is not None:
            return recovered
        from factorlab.models.receipts import PredictionReceipt
        from factorlab.application.prediction_ensemble import construct_ensemble_targets
        receipt = PredictionReceipt.load(work.payload['receipt_path'],
                                         expected_id=work.inputs['receipt_id'])
        import pandas as pd
        from factorlab.models.rolling import RollingDefinition, assemble_rolling
        configuration = dict(work.parameters)
        calendar = configuration.pop('signal_dates')
        definition = RollingDefinition(**configuration.pop('rolling_definition'))
        decisions = pd.DataFrame(configuration.pop('decisions'))
        universe = pd.DataFrame(configuration.pop('expected_universe'))
        admitted = assemble_rolling([receipt], definition=definition,
                                    decisions=decisions, expected_universe=universe)
        if not admitted.candidates.groupby('date').eligible.any().all():
            raise NotReady('missing_prediction: no eligible rolling candidate')
        targets = construct_ensemble_targets(admitted.predictions, calendar, **configuration)
        payload = dict(operation=operation, receipt_id=receipt.receipt_id,
                       configuration=work.parameters,
                       targets=json.loads(targets.to_json(orient='records', date_format='iso')))
        target = self._path(operation)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=target.parent, prefix='.targets-')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(dict(payload, targets_id=identity(payload)), stream,
                          sort_keys=True, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.link(temporary, target)
        finally:
            Path(temporary).unlink()
        return self.recover(work, directory, operation)


class PredictionConsumerHandler:
    """Independent consumer node delegating side effects to an existing adapter.

    Node parameters: dependency, consumer. Adapters implement the maintenance
    handler protocol; prepare receives the original context, and recover must
    query actual external consumption, not a local synthetic activation marker.
    Missing adapter registration means inactive_consumer and spends no retry.
    """

    def __init__(self, consumers):
        self.consumers = dict(consumers)

    def prepare(self, context):
        base = _work(context)
        consumer_id = context['node']['parameters']['consumer']
        if consumer_id not in self.consumers:
            raise NotReady('inactive_consumer')
        prepared = self.consumers[consumer_id].prepare(context)
        return Work(inputs=dict(base.inputs, consumer_inputs=prepared.inputs),
                    parameters={'consumer_id': consumer_id, 'consumer_parameters': prepared.parameters},
                    payload=prepared.payload)

    def _adapter(self, work):
        consumer_id = work.parameters['consumer_id']
        if consumer_id not in self.consumers:
            raise NotReady('inactive_consumer')
        prepared = Work(inputs=work.inputs['consumer_inputs'],
                        parameters=work.parameters['consumer_parameters'], payload=work.payload)
        return self.consumers[consumer_id], prepared

    def recover(self, work, directory, operation):
        adapter, prepared = self._adapter(work)
        return adapter.recover(prepared, directory, operation)

    def execute(self, work, directory, operation):
        adapter, prepared = self._adapter(work)
        recovered = adapter.recover(prepared, directory, operation)
        if recovered is not None:
            return recovered
        return adapter.execute(prepared, directory, operation)
