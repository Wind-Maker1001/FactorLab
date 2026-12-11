"""Model-level receipt selection with explicit expiry and durable choice recovery."""
import json
from dataclasses import replace
from pathlib import Path

import pandas as pd

from factorlab.models.receipts import PredictionReceipt
from factorlab.models.rolling import RollingDefinition, assemble_rolling
from .maintenance import NotReady, Work, identity, instant


class ModelSelectionHandler:
    """Parameters: definition or definition_dependency, plus prediction_dependency.

    Definition fields: rolling (RollingDefinition kwargs), decisions (date,
    decision_at records), universe (date,symbol records), candidates (receipt_path,
    receipt_id,model_valid_until,prediction_valid_until records). Definition
    dependencies provide the same object under ``definition``. TTLs are exclusive.
    """

    def prepare(self, context):
        parameters = context['node']['parameters']
        spec = parameters.get('definition')
        if spec is None:
            spec = context['dependencies'][parameters['definition_dependency']]['definition']
        candidates = list(spec['candidates'])
        current = context['dependencies'].get(parameters.get('prediction_dependency'))
        if current is not None:
            candidates.append({name: current[name] for name in (
                'receipt_path', 'receipt_id', 'model_valid_until', 'prediction_valid_until')})
        unique = {}
        for candidate in candidates:
            key = candidate['receipt_id']
            if key in unique and unique[key] != candidate:
                raise ValueError('Conflicting candidate receipt metadata')
            unique[key] = candidate
        frozen = dict(spec, candidates=list(unique.values()))
        return Work(inputs={'definition_id': identity(frozen)}, parameters={},
                    payload=dict(frozen, selection=self._select(frozen)))

    def _select(self, spec):
        decisions = pd.DataFrame(spec['decisions'])
        universe = pd.DataFrame(spec['universe'])
        rolling = RollingDefinition(**spec['rolling'])
        def for_date(date):
            return replace(rolling, target_windows=tuple((d, w) for d, w in rolling.target_windows
                if pd.Timestamp(d) == pd.Timestamp(date)))

        frames, refs, expiry = [], {}, []
        for candidate in spec['candidates']:
            receipt = PredictionReceipt.load(candidate['receipt_path'], expected_id=candidate['receipt_id'])
            refs[receipt.receipt_id] = candidate
            for decision in decisions.itertuples(index=False):
                clock = instant(decision.decision_at)
                reason = ('expired_model' if clock >= instant(candidate['model_valid_until']) else
                          'missing_prediction' if clock >= instant(candidate['prediction_valid_until']) else None)
                expiry.append(dict(receipt_id=receipt.receipt_id, date=decision.date, reason=reason))
                if reason is not None:
                    continue
                result = assemble_rolling([receipt], definition=for_date(decision.date),
                    decisions=pd.DataFrame([decision._asdict()]),
                    expected_universe=universe.loc[pd.to_datetime(universe.date).eq(pd.Timestamp(decision.date))])
                if not result.candidates.empty and result.candidates.eligible.any():
                    frames.append((decision.date, receipt))
        selected = []
        audits = []
        for decision in decisions.itertuples(index=False):
            available = [receipt for date, receipt in frames if date == decision.date]
            result = assemble_rolling(available, definition=for_date(decision.date),
                decisions=pd.DataFrame([decision._asdict()]),
                expected_universe=universe.loc[pd.to_datetime(universe.date).eq(pd.Timestamp(decision.date))])
            audits.extend(json.loads(result.candidates.to_json(orient='records', date_format='iso')))
            ids = result.predictions.receipt_id.dropna().unique()
            if len(ids) != 1:
                reasons = [row['reason'] for row in expiry if row['date'] == decision.date]
                raise NotReady('expired_model' if reasons and all(r == 'expired_model' for r in reasons)
                               else 'missing_prediction')
            selected.append(ids[0])
        if not selected or len(set(selected)) != 1:
            raise NotReady('missing_prediction: target dates require different model receipts')
        return dict(chosen=refs[selected[0]], expiry=expiry, candidates=audits)

    def execute(self, work, directory, operation):
        recovered = self.recover(work, directory, operation)
        if recovered is not None:
            return recovered
        selection = work.payload.get('selection')
        if selection is None:
            # Pending jobs persisted before prepared selections still carry the definition.
            selection = self._select(work.payload)
        chosen = selection['chosen']
        PredictionReceipt.load(chosen['receipt_path'], expected_id=chosen['receipt_id'])
        result = dict(chosen, operation=operation)
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        payload = dict(operation=operation, definition_id=work.inputs['definition_id'],
                       result=result, expiry=selection['expiry'], candidates=selection['candidates'])
        with (directory / 'selection.json').open('x', encoding='utf-8') as stream:
            json.dump(payload, stream, sort_keys=True, allow_nan=False)
        return result

    def recover(self, work, directory, operation):
        path = Path(directory) / 'selection.json'
        if not path.is_file():
            return None
        audit = json.loads(path.read_text(encoding='utf-8'))
        if audit['operation'] != operation or audit['definition_id'] != work.inputs['definition_id']:
            raise ValueError('Selection recovery identity mismatch')
        result = audit['result']
        PredictionReceipt.load(result['receipt_path'], expected_id=result['receipt_id'])
        return result
