from dataclasses import FrozenInstanceError, replace
from decimal import Decimal
import json

import pytest

from factorlab.experiments.grid_parameter_space import (
    describe, load_base,
)


@pytest.fixture
def base(tmp_path):
    definition = dict(
        grid=dict(mode='geometric', lower=80, upper=120, levels=4,
            initial_cash=1000, initial_inventory=0, initial_price=100,
            quantity=10, max_inventory=100, max_cash_committed=1000,
            fee_bps=4, slippage_bps=6),
        rules=dict(min_notional='5', min_quantity='0.01', quantity_unit='0.01',
            step_size='0.01', tick_size='0.01'),
        capital='1000', fee_rate='.0004', slippage='.0006', capacity='.10')
    path = tmp_path / 'synthetic-definition.json'
    path.write_text(json.dumps(definition), encoding='utf-8')
    return load_base(path)


def test_frozen_definition_roundtrip(base, tmp_path):
    path = tmp_path / 'base.json'
    path.write_text(json.dumps(describe(base)), encoding='utf-8')
    restored = load_base(path)
    assert restored == base
    assert hash(restored) == hash(base)
    with pytest.raises(FrozenInstanceError):
        restored.grid.levels = 16
    assert describe(base)['rules']['quantity_unit'] == '0.01'






def test_nonzero_inventory_uses_explicit_quantity_unit(base):
    # A low quote makes the legacy strategy's integer-unit validation admissible.
    grid = replace(base.grid, initial_price=1, lower=.8, upper=1.2)
    low_price = replace(base, grid=grid)
    config = replace(low_price, grid=replace(low_price.grid, initial_inventory=50))
    assert config.grid.initial_cash == 1000
    assert config.packed(4096)[3][4] == 50
    assert config.rules.quantity_unit == Decimal('.01')


def test_cost_mismatch_is_rejected(base, tmp_path):
    definition = describe(base)
    definition['fee_rate'] = '.0008'
    path = tmp_path / 'mismatch.json'
    path.write_text(json.dumps(definition), encoding='utf-8')
    with pytest.raises(ValueError, match='costs must agree'):
        load_base(path)


