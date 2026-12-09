from dataclasses import FrozenInstanceError, replace
from decimal import Decimal
import json
from pathlib import Path

import pytest

from factorlab.experiments.grid_parameter_space import (
    describe, load_base,
)


@pytest.fixture
def base():
    return load_base(Path(__file__).resolve().parents[2] / 'configs' / 'mc05_f02_grid_tail.json')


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


