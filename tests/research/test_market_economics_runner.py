from dataclasses import asdict
import json
from pathlib import Path

import pytest

from factorlab.experiments.market_economics import prepare, validate_inputs
from factorlab.experiments.research_tasks import load_manifest, input_path
from factorlab.research.data_versions import DataVersionStore
from tests.research.test_market_economics_study import venue, definition


def test_registered_pinned_store_execution_and_input_binding(tmp_path):
    from factorlab.experiments.research_batch import execute_task
    from factorlab.experiments.research_workloads import admission_task
    roots, bindings = {}, []
    for name in ('gate', 'bitget'):
        data = venue(name)
        normalized = tmp_path / (name + '_acquisition')
        symbol = data.contract.instrument_id
        directory = normalized / symbol
        directory.mkdir(parents=True)
        bars = data.bars.copy()
        bars['quote_volume'] = bars.volume * bars.close
        bars['taker_buy_volume'] = None
        bars['taker_buy_quote_volume'] = None
        bars.to_parquet(directory / 'bars_1h.parquet', index=False)
        data.funding.to_parquet(directory / 'funding.parquet', index=False)
        (directory / 'current_rules.json').write_text(json.dumps(asdict(data.contract)))
        (normalized / 'qualification_manifest.json').write_text(json.dumps(dict(
            symbols={symbol: dict(historical_rules_verified=False)},
            source_identity=dict(provider=name.upper() + '_PUBLIC', calendar='UTC_CONTINUOUS'))))
        roots[name] = tmp_path / name
        manifest = DataVersionStore(roots[name]).update(normalized)
        bindings.append(dict(venue=name, symbol=symbol, version=manifest['version_id']))
    spec = definition()
    spec['venues'] = bindings
    source = tmp_path / 'definition.json'
    source.write_text(json.dumps(spec))
    marker = prepare(source, roots, tmp_path / 'portable', 'a' * 40)
    manifest = load_manifest(marker)
    task = manifest['tasks'][0]
    admitted = admission_task(task, marker.parent)
    assert admitted['parameters']['estimated_host_bytes'] > 0
    out = tmp_path / 'result'
    out.mkdir()
    execute_task(task, 'cpu', out, marker.parent, 'a' * 40)
    report = json.loads((out / 'report.json').read_text())
    study = json.loads((out / 'study.json').read_text())
    assert report['qualification'] == 'DATA_LIMITED'
    assert study['cases'][0]['legs'][0]['historical_actual_funding'] is None
    assert len(study['cases'][0]['legs'][0]['funding_events']) == 4
    inputs = {name: input_path(marker.parent, path) for name, path in task['inputs'].items()}
    inputs.pop('gate_partition_0')
    with pytest.raises((KeyError, ValueError)):
        validate_inputs(inputs)
