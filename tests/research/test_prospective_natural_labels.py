import importlib.util
import json
from pathlib import Path

import pandas as pd
import pytest

from factorlab.dataset.identity import file_hash
from factorlab.experiments.maintenance import NotReady

script = Path(__file__).resolve().parents[2] / 'tools/validation/p21_05_natural_labels.py'
spec = importlib.util.spec_from_file_location('natural_labels_validation', script)
natural = importlib.util.module_from_spec(spec)
spec.loader.exec_module(natural)


def source_fixture(tmp_path):
    (tmp_path / 'raw').mkdir()
    symbols = {}
    for symbol, final in [('A', 120.), ('B', 80.)]:
        values = [100., 100., final]
        raw = dict(chart=dict(result=[dict(timestamp=[int(pd.Timestamp(day + 'T14:30Z').timestamp())
            for day in ['2026-12-04', '2026-12-07', '2026-12-08']], indicators=dict(
                quote=[dict(open=values, close=values, high=values, low=values, volume=[100.] * 3)],
                adjclose=[dict(adjclose=values)]))]))
        path = tmp_path / 'raw' / (symbol + '.json')
        path.write_text(json.dumps(raw))
        symbols[symbol] = dict(sha256=file_hash(path), retrieved_at='2026-12-08T15:00:00Z')
    (tmp_path / 'source.json').write_text(json.dumps(dict(symbols=symbols)))
    contract = dict(universe=['A', 'B'], label_maturity=dict(entry='2026-12-07T14:30:00Z',
        exit='2026-12-08T14:30:00Z'), evaluation=dict(prediction_arguments=dict(calendar=['2026-12-04'])))
    return contract


def test_real_labels_reuse_original_cross_sectional_math(tmp_path):
    contract = source_fixture(tmp_path)
    labels, evidence = natural.prepare_labels(tmp_path, contract, as_of='2026-12-08T16:00Z')
    assert labels.sort_values('symbol').label.tolist() == pytest.approx([1., -1.])
    assert labels.available_at.eq(pd.Timestamp('2026-12-08T15:00Z')).all()
    assert labels.label_exit.eq(pd.Timestamp('2026-12-08T14:30Z')).all()
    assert evidence['source_receipt_sha256'] == file_hash(tmp_path / 'source.json')


@pytest.mark.parametrize('clock, acquired, exception, reason', [
    ('2026-12-07T16:00Z', '2026-12-08T15:00Z', NotReady, 'labels_not_mature'),
    ('2026-12-08T16:00Z', '2026-12-08T17:00Z', ValueError, 'in the future'),
    ('2026-12-08T16:00Z', '2026-12-07T16:00Z', NotReady, 'predates_exit'),
])
def test_label_acquisition_cannot_manufacture_maturity(tmp_path, clock, acquired, exception, reason):
    contract = source_fixture(tmp_path)
    path = tmp_path / 'source.json'
    source = json.loads(path.read_text())
    source['symbols']['A']['retrieved_at'] = acquired
    path.write_text(json.dumps(source))
    with pytest.raises(exception, match=reason):
        natural.prepare_labels(tmp_path, contract, as_of=clock)


def test_label_raw_revision_requires_new_receipt(tmp_path):
    contract = source_fixture(tmp_path)
    (tmp_path / 'raw/A.json').write_text('{}')
    with pytest.raises(ValueError, match='Source differs'):
        natural.prepare_labels(tmp_path, contract, as_of='2026-12-08T16:00Z')
