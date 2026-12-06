import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
import json
import pandas as pd
import numpy as np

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


@pytest.mark.parametrize('retrieved,pending', [('2026-12-04T20:59Z', True), ('2026-12-04T21:01Z', False)])
def test_daily_source_requires_actual_post_close_retrieval(tmp_path, retrieved, pending):
    dates = pd.bdate_range(end='2026-12-04', periods=65)
    values = np.arange(65, dtype=float) + 100
    raw = dict(chart=dict(result=[dict(timestamp=[int(d.tz_localize('America/New_York').timestamp()) for d in dates],
        indicators=dict(quote=[dict(open=values.tolist(), high=(values+1).tolist(), low=(values-1).tolist(),
            close=values.tolist(), volume=[100.] * 65)], adjclose=[dict(adjclose=values.tolist())]))]))
    (tmp_path / 'raw').mkdir()
    path = tmp_path / 'raw/A.json'
    path.write_text(json.dumps(raw))
    (tmp_path / 'source.json').write_text(json.dumps(dict(symbols=dict(A=dict(sha256=file_hash(path), retrieved_at=retrieved)))))
    features, status = natural.prepare_features(tmp_path, dict(universe=dict(symbols=['A'])),
        pd.Timestamp('2026-12-04'), pd.Timestamp('2026-12-06T14:00Z'))
    if pending:
        assert features is None and status['status'] == 'PENDING_SESSION_CLOSE'
    else:
        assert features is not None
