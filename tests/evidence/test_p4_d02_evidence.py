"""Evidence follow-up experiments must not certify supplier contracts."""
import json
import math

import pytest

from factorlab.data.bounded_evidence import analyze_precision
from decimal import Decimal

DATES = ('2025-01-02', '2025-01-03', '2025-01-06', '2025-01-07')
VERSIONS = dict(csmar='synthetic-left-v1', bigquant='synthetic-right-v1')

def analyze(raw):
    return analyze_precision(raw, source_versions=VERSIONS, dates=DATES)


def sample():
    rows, native = [], []
    for date in DATES:
        cs, bq = 123456789.0, math.nextafter(123456789.0, math.inf)
        rows.append({'date': date, 'csmar': f'np.float64({cs!r})',
                     'bigquant': f'np.float64({bq!r})',
                     'bigquant_minus_csmar_exact': str(Decimal.from_float(bq) - Decimal.from_float(cs))})
        native.append({'date': date, 'native_Dnvaltrd': '123456789'})
    return {'source_versions': dict(VERSIONS), 'differences': rows, 'native_amounts': native}


def test_rounding_agreement_does_not_swallow_exact_difference_or_certify_unit():
    result = analyze(json.dumps(sample()).encode())
    assert all(not row['exact_equal'] and row['adjacent_binary64'] for row in result['observations'])
    assert all(row['candidate_decimal_places_equal']['2'] for row in result['observations'])
    assert result['exact_cross_source_status'] == 'FAIL'
    assert result['economic_unit_bigquant'] == result['historical_known_at'] == 'UNKNOWN'
    assert result['supplier_algorithm'] == 'UNRESOLVED'
    assert not result['candidate_rule_certified']


@pytest.mark.parametrize('mutation', ['version', 'date', 'delta', 'expression'])
def test_invalid_private_sample_is_rejected(mutation):
    data = sample()
    if mutation == 'version':
        data['source_versions']['bigquant'] = 'other'
    elif mutation == 'date':
        data['differences'].pop()
    elif mutation == 'delta':
        data['differences'][0]['bigquant_minus_csmar_exact'] = '0'
    else:
        data['differences'][0]['csmar'] = '__import__("os")'
    with pytest.raises(ValueError):
        analyze(json.dumps(data).encode())




