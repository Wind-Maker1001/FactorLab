import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from factorlab.dataset.identity import file_hash

script = Path(__file__).resolve().parents[2] / 'tools/validation/p21_05_natural_model.py'
spec = importlib.util.spec_from_file_location('natural_validation', script)
natural = importlib.util.module_from_spec(spec)
spec.loader.exec_module(natural)


@pytest.mark.parametrize('changed', ['source', 'universe', 'feature_id', 'implementation'])
def test_natural_input_cannot_escape_frozen_bindings(tmp_path, changed):
    source = tmp_path / 'source.json'
    source.write_text('{}')
    contract = dict(universe=['A'], data_sources=[dict(source_id='yahoo-US23', version=file_hash(source))],
                    feature_id='original', feature_implementation=natural.feature_implementation())
    protocol = dict(universe=dict(symbols=['A']))
    provenance = SimpleNamespace(feature_id='original')
    natural.validate_input_contract(contract, protocol, tmp_path, provenance)
    if changed == 'source':
        source.write_text('{"revision":1}')
    elif changed == 'universe':
        protocol['universe']['symbols'] = ['B']
    elif changed == 'feature_id':
        contract['feature_id'] = 'other'
    else:
        contract['feature_implementation']['factorlab.factors.momentum'] = 'other-code'
    with pytest.raises(ValueError):
        natural.validate_input_contract(contract, protocol, tmp_path, provenance)
