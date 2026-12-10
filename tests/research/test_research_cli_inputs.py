"""Shared offline runner inputs retain CLI defaults and frozen-data checks."""
import argparse
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from tools.research import run_grid_monte_carlo as monte_carlo
from tools.research import run_mc_grid_tail_convergence as convergence


def test_monte_carlo_argument_defaults():
    parser = argparse.ArgumentParser()
    monte_carlo.add_input_arguments(parser)
    monte_carlo.add_path_arguments(parser)
    args = parser.parse_args(['--snapshot', 'snapshot', '--as-of', '2026-01-01',
                              '--start', '2026-01-02', '--output', 'output'])
    assert vars(args) == dict(snapshot='snapshot', as_of='2026-01-01', start='2026-01-02',
                             output='output', paths=16, steps=168, batch_size=8, seed=710)


def test_baseline_inputs_preserve_mode_rules_and_historical_anchor(tmp_path, monkeypatch):
    baseline_config = dict(mode='arithmetic', initial_price=101., quantity=3)
    baseline_rules = dict(quantity_unit='1', step_size='1', tick_size='.01',
                          min_quantity='1', min_notional='5')
    (tmp_path / 'config.json').write_text(json.dumps(baseline_config), encoding='utf-8')
    (tmp_path / 'rules.json').write_text(json.dumps(baseline_rules), encoding='utf-8')
    calls = []
    expected = object(), {'data_version': 'frozen'}

    def historical(snapshot, as_of, anchor):
        calls.append((snapshot, as_of, anchor))
        return expected

    monkeypatch.setattr(monte_carlo, 'historical_input', historical)
    config, rules, inputs, receipt = monte_carlo.load_grid_inputs(
        'snapshot', '2026-01-01', root=tmp_path,
        baseline_config='config.json', baseline_rules='rules.json')
    assert config.mode == 'geometric'
    assert config.initial_price == 101. and config.quantity == 3
    assert vars(rules) == {key: Decimal(value) for key, value in baseline_rules.items()}
    assert calls == [('snapshot', '2026-01-01', config.initial_price)]
    assert (inputs, receipt) == expected


@pytest.mark.parametrize('field', ['data_version', 'bars_sha256'])
def test_frozen_input_mismatch_rejected(monkeypatch, field):
    dataset = dict(data_version='frozen', bars_sha256='bars')
    receipt = dataset | {field: 'changed'}
    monkeypatch.setattr(convergence, 'historical_input', lambda *args: (object(), receipt))
    with pytest.raises(ValueError, match=f'frozen input identity differs: {field}'):
        convergence.frozen_inputs('snapshot', dict(as_of='2026-01-01', dataset=dataset),
                                  SimpleNamespace(initial_price=100.))


def test_frozen_inputs_keep_extra_receipt_fields(monkeypatch):
    dataset = dict(data_version='frozen', bars_sha256='bars')
    inputs, receipt = object(), dataset | dict(observations=100)
    monkeypatch.setattr(convergence, 'historical_input', lambda *args: (inputs, receipt))
    actual = convergence.frozen_inputs('snapshot', dict(as_of='2026-01-01', dataset=dataset),
                                       SimpleNamespace(initial_price=100.))
    assert actual == (inputs, receipt)
