"""External package construction and causal strategy behavior."""
import json
from decimal import Decimal

import pytest

from examples.strategy_package_research.prepare import prepare
from examples.strategy_package_research.strategy import MovingAverageReference
from factorlab.strategies.package import load_package, manifest_spec


def test_prepare_builds_installed_external_package_and_data_only_manifest(tmp_path):
    path = prepare(tmp_path, commit='a' * 40, capital='250000', fee_bps=7., lookback=4,
                   output_level='full')
    runner = json.loads(path.read_text())
    task = runner['tasks'][0]
    assert task['entry'] == 'strategy_package_replay'
    assert task['parameters'] == {}
    assert all(value.endswith('.json') for value in task['inputs'].values())
    assert 'releases' not in json.dumps(runner)
    definition = json.loads((tmp_path / 'definition.json').read_text())
    manifest = load_package(tmp_path / 'releases' / definition['package_id'])
    namespace = {}
    source = tmp_path / 'releases' / definition['package_id'] / 'strategy.py'
    exec(compile(source.read_text(), str(source), 'exec'), namespace)
    external = namespace['MovingAverageReference'](**manifest['configuration'])
    assert external.describe() == manifest_spec(manifest)
    assert external.describe().symbols == ['IBM', 'ORCL']
    assert definition['account']['initial_cash'] == 250000
    assert definition['output_level'] == 'full'
    assert json.loads((tmp_path / 'fees.json').read_text())['periods'][0]['buy_bps'] == 7
    calendar = json.loads((tmp_path / 'calendar.json').read_text())
    bars = json.loads((tmp_path / 'bars.json').read_text())
    assert calendar['sessions'][-1]['date'] > bars[-1]['date']
    assert all(bar['raw_low'] <= bar['raw_open'] <= bar['raw_high'] and
               bar['raw_low'] <= bar['raw_close'] <= bar['raw_high'] for bar in bars)


def event(closes, risk_on=True):
    return {'symbols': {symbol: {'history': {'closed_bar': [
        {'payload': {'close': close}} for close in closes]}} for symbol in ['IBM', 'ORCL']},
        'references': {'SYNTHETIC_REGIME': {'history': {'feature': [
            {'payload': {'risk_on': risk_on}}]}}}}


def test_external_strategy_restores_state_and_reference_switches_exposure():
    strategy = MovingAverageReference()
    first = strategy.decide(event([10, 11, 12]), {})
    assert first.targets == {'IBM': Decimal('.4'), 'ORCL': Decimal('.4')}
    restored = json.loads(json.dumps(first.state))
    second = MovingAverageReference().decide(event([11, 12, 13], False), restored)
    assert second.targets == {'IBM': Decimal(0), 'ORCL': Decimal(0)}
    assert second.state['events'] == 2
    assert second.state['transitions'] == 2
    falling = strategy.decide(event([12, 11, 10]), {})
    assert all(weight == 0 for weight in falling.targets.values())


def test_prepare_requires_full_commit(tmp_path):
    with pytest.raises(ValueError, match='full source commit'):
        prepare(tmp_path, commit='short')
