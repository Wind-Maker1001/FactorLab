"""Composed strategy through the existing pinned prediction replay seam."""
from dataclasses import asdict
import json
from pathlib import Path
import shutil

import pandas as pd
import pytest

from examples.strategy_package_research.composed import ComposedMomentum
from factorlab.models.receipts import PredictionReceipt
from factorlab.research.strategy_package_replay import run_replay
from factorlab.strategies.events import ReferenceUnavailable
from factorlab.strategies.loader import StrategyWorkerError
from factorlab.strategies.package import build_package, install_package
from tests.research.test_strategy_package_models import receipt, _bind_receipts
from tests.research.test_strategy_package_replay import fixture


@pytest.mark.parametrize('publication', ['on_time', 'missing', 'late', 'manual_stale', 'manual_undated'])
def test_composed_receipt_prediction_workflow(tmp_path, publication):
    _, definition, inputs = fixture(tmp_path)
    calendar = json.loads(inputs['calendar'].read_text(encoding='utf-8'))
    calendar['timezone'] = 'America/New_York'
    inputs['calendar'].write_text(json.dumps(calendar), encoding='utf-8')
    source = tmp_path / 'composed-source'
    source.mkdir()
    shutil.copyfile(Path(__file__).parents[2] / 'examples/strategy_package_research/composed.py',
                    source / 'composed.py')
    configuration = dict(symbols=['ONE', 'TWO'], lookback=1, second_window=1,
                         trend_filter=False, count=1, capital='10000',
                         calendar_id='synthetic', prediction_source='receipts', rebalance_every=1)
    spec = asdict(ComposedMomentum(**configuration).describe())
    requirements = {key: spec[key] for key in ('data', 'schedule', 'state', 'capital', 'execution')}
    requirements['capital']['requested'] = '10000'
    archive = tmp_path / 'composed.zip'
    manifest = build_package(source, dict(schema_version=2, interface='FACTORLAB_DECISION_V2',
        strategy_id=spec['strategy_id'], strategy_version=spec['version'], market=spec['market'],
        account_id=spec['account_id'], symbols=spec['symbols'], execution_mode=spec['decision_kind'],
        requirements=requirements, code_commit='a' * 40, entrypoint='composed:ComposedMomentum',
        configuration=configuration, files={'composed.py': ''}, dependencies=[],
        evidence={'synthetic': True}, migration='wait_flat'), archive)
    release, _ = install_package(archive, tmp_path / 'composed-releases')
    definition['package_id'] = manifest['package_id']
    inputs.pop('reference_observations')
    rows = []
    for day in pd.bdate_range('2026-11-16', '2026-11-20'):
        date = str(day.date())
        if date == '2026-11-18' and publication == 'missing':
            continue
        hour = '22' if date == '2026-11-18' and publication == 'late' else '20'
        for symbol, score in [('ONE', 1.), ('TWO', -1.)]:
            rows.append(dict(date=date, symbol='PREDICTION_' + symbol, score=score, status='AVAILABLE',
                             generated_at=date + 'T' + hour + ':00:00Z',
                             available_at=date + 'T' + hour + ':00:00Z'))
    model = PredictionReceipt(receipt().provenance, pd.DataFrame(rows))
    if publication.startswith('manual_'):
        references = {}
        for symbol in ('ONE', 'TWO'):
            references['PREDICTION_' + symbol] = {'prediction': [dict(
                observed_at='2026-11-16T20:00:00Z', effective_at='2026-11-16T20:00:00Z',
                source='receipts', payload=dict(score=1., known_at='2026-11-16T20:00:00Z',
                    provenance={'fixture': 'manual'},
                    **({'date': '2026-11-16'} if publication == 'manual_stale' else {})))]}
        inputs['reference_observations'] = tmp_path / 'manual-predictions.json'
        inputs['reference_observations'].write_text(json.dumps(references), encoding='utf-8')
    else:
        _bind_receipts(tmp_path, inputs, {'prediction_receipt_composed': model})
    output = tmp_path / 'composed-output'
    if publication != 'on_time':
        target = {'manual_stale': '2026-11-17', 'manual_undated': '2026-11-17'}.get(publication, '2026-11-18')
        error = StrategyWorkerError if publication.startswith('manual_') else ReferenceUnavailable
        with pytest.raises(error, match=target):
            run_replay(release, definition, inputs, output)
        return
    run_replay(release, definition, inputs, output)
    events = json.loads((output / 'events.json').read_text(encoding='utf-8'))
    for event in events:
        for symbol in ('ONE', 'TWO'):
            payload = event['references']['PREDICTION_' + symbol]['observations']['prediction']['payload']
            assert payload['date'] == event['event_id'].split(':', 1)[1][:10]
            assert payload['provenance']['receipt_id'] == model.receipt_id
    assert json.loads((output / 'checkpoint.json').read_text())['committed_count'] == len(events)
