"""Independent candidate derivation preserves research and admission boundaries."""
import importlib.util
import json
from pathlib import Path

import pytest


_spec = importlib.util.spec_from_file_location('candidate_tool',
    Path(__file__).parents[1] / 'tools' / 'qualify_independent_candidate.py')
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)


_diff_spec = importlib.util.spec_from_file_location('candidate_differential',
    Path(__file__).parents[1] / 'tools' / 'compare_independent_candidate.py')
differential = importlib.util.module_from_spec(_diff_spec)
_diff_spec.loader.exec_module(differential)


def test_quantity_differential_uses_official_alias_and_signed_delta():
    assert differential.quantity_difference(
        {'BRK-B': '2.5', 'MU': '-1'}, {'BRK.B': '3', 'BA': '4'}, {'BRK-B': 'BRK.B'}) == {
            'BA': 4, 'BRK.B': .5, 'MU': 1}


def test_acquisition_extends_calendar_without_shifting_signal_cutoff(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from factorlab.integrations.alpaca.http import AlpacaConfig
    from factorlab.integrations.alpaca.market_data.service import MarketDataService

    monkeypatch.setattr(AlpacaConfig, 'from_file', lambda _: SimpleNamespace(
        key_id='test', secret_key='test', base_url='https://paper-api.alpaca.markets'))
    # Stop at the connection boundary; no remote requests or history acquisition.
    calls = []
    def connect(client, cache, *, start, end):
        calls.append(dict(start=start, end=end))
        raise ValueError('connection boundary')
    monkeypatch.setattr(MarketDataService, 'connect', connect)
    plan = tmp_path / 'plan.json'
    tool.write_json(plan, [{'configuration': {'history_limit': 252}}])
    with pytest.raises(ValueError, match='connection boundary'):
        tool.acquire(plan, 'unused', '2025-12-30', tmp_path / 'qualification')
    assert calls == [{'start': '2024-07-14', 'end': '2026-01-06'}]


def test_declared_partial_history_allows_only_leading_gap():
    import pandas as pd

    days = pd.date_range('2025-02-20', periods=6, freq='B')
    listed = days[2:]
    assert differential.required_history_days(days, listed, partial=True).equals(listed)
    with pytest.raises(ValueError, match='missing required warmup'):
        differential.required_history_days(days, listed, partial=False)
    with pytest.raises(ValueError, match='missing required warmup'):
        differential.required_history_days(days, listed.delete(1), partial=True)
    with pytest.raises(ValueError, match='missing required warmup'):
        differential.required_history_days(days, listed[:-1], partial=True)


def identity():
    return dict(observed_at='2026-12-05T13:47:59+00:00', assets={'BRK-B': {
        'official_symbol': 'BRK.B', 'asset': dict(id=tool.BRK_ID, symbol='BRK.B',
        exchange='NYSE', name='BERKSHIRE HATHAWAY Class B', **{'class': 'us_equity'})}})


def test_derive_preserves_recipe_and_execution(tmp_path):
    source = [dict(private_source='private', destination='original.zip', runtime='portfolio',
        account_id='offline-validation', capital='300000', evidence={'composition': 'equal'},
        configuration=dict(version='equal', input_columns=['BRK-B'], trade_symbols=['BRK-B'],
            symbol_mapping={'BRK-B': 'BRK-B'}, reference_source='FROZEN_DELIVERY',
            benchmark_series='FROZEN_SP500_TOTAL_RETURN',
            execution=dict(shorting=True, fractional_quantities=True),
            portfolio={'method': 'equal'}, research_costs={'fee': .001}))]
    plan = tmp_path / 'original.json'
    proof = tmp_path / 'identity.json'
    tool.write_json(plan, source)
    tool.write_json(proof, identity())
    before = plan.read_bytes()
    result = tool.read_json(tool.derive(plan, proof, tmp_path / 'candidate'))[0]
    cfg = result['configuration']
    assert plan.read_bytes() == before
    assert cfg['symbol_mapping'] == {'BRK-B': 'BRK.B'}
    assert cfg['input_columns'] == ['BRK-B']
    assert cfg['trade_symbols'] == ['BRK-B']
    assert cfg['reference_source'] == 'ALPACA:iex'
    assert cfg['benchmark_series'] == '^SP500TR'
    assert cfg['feed'] == 'iex'
    assert cfg['execution'] == source[0]['configuration']['execution']
    assert cfg['portfolio'] == source[0]['configuration']['portfolio']
    assert cfg['research_costs'] == source[0]['configuration']['research_costs']
    assert result['account_id'] == 'offline-validation'
    assert result['destination'] != source[0]['destination']
    assert result['evidence']['independent_candidate']['admitted'] is False
    assert result['evidence']['independent_candidate']['equivalence_claimed'] is False


@pytest.mark.parametrize('field,value', [('id', 'wrong'), ('symbol', 'BRK-B'),
    ('exchange', 'NASDAQ'), ('name', 'Class A')])
def test_reject_wrong_berkshire_identity(field, value):
    proof = identity()
    proof['assets']['BRK-B']['asset'][field] = value
    with pytest.raises(ValueError, match='identity mismatch'):
        tool.verify_identity(proof, ['BRK-B'])
