"""Composite financial identities survive revisions and immutable publication."""
import json
from decimal import Decimal

import pandas as pd
import pytest

from factorlab.data.hub.hub import DataHub
from factorlab.data.hub.research import ResearchDataAdapter
from factorlab.research.data_versions import DataVersionStore


def fact_source(tmp_path, name, values):
    root = tmp_path / name
    target = root / 'SEC__0000040545'
    target.mkdir(parents=True)
    rows = []
    for concept, accession, value in values:
        rows.append(dict(cik='0000040545', entity_name='Example', taxonomy='us-gaap',
            concept=concept, unit='USD', period_start=None, period_end='2009-09-30',
            value=value, value_type='decimal', accession=accession, form='10-Q',
            filed='2009-11-02', fy='2009', fp='Q3', frame=None,
            accepted_at=pd.Timestamp('2009-11-02T21:05:47Z'), historical_evidence=False,
            acceptance_provenance=None, raw_provenance=None, accession_provenance=None))
    pd.DataFrame(rows).to_parquet(target / 'financial_facts.parquet', index=False)
    (root / 'qualification_manifest.json').write_text(json.dumps(dict(
        datasets=['financial_facts'], symbols={'SEC__0000040545': {}},
        source_identity=dict(provider='SEC_EDGAR', calendar='FISCAL_PERIOD'))))
    return root


def test_facts_composite_identity_revision_and_pinned_hub(tmp_path):
    store = DataVersionStore(tmp_path / 'store')
    huge = '123456789012345678901234567890.1234567890123456789'
    first = store.update(fact_source(tmp_path, 'one', [('Assets', 'a', huge), ('Revenue', 'a', '2')]))
    second = store.update(fact_source(tmp_path, 'two', [('Assets', 'b', '4')]))
    third = store.update(fact_source(tmp_path, 'three', [('Assets', 'a', '5')]))
    assert second['change_kind'] == third['change_kind'] == 'revision'
    hub = DataHub({'sec': ResearchDataAdapter(store.root, first['version_id'])})
    result = hub.read('sec', 'financial_facts', security_id='40545', start='2009-01-01', end='2009-12-31')
    assert len(result.data) == 2
    assert Decimal(result.data.loc[result.data.concept.eq('Assets'), 'value'].iloc[0]) == Decimal(huge)
    current = DataHub({'sec': ResearchDataAdapter(store.root, third['version_id'])})
    all_rows = current.read('sec', 'financial_facts', security_id='40545', start='2009-01-01', end='2009-12-31').data
    assert len(all_rows) == 3
    historical = current.read('sec', 'financial_facts', security_id='40545', start='2009-01-01', end='2009-12-31',
                              knowledge_as_of='2009-12-01T00:00:00Z').data
    assert historical.empty


def test_duplicate_fact_identity_rejected_without_dropping_other_concepts(tmp_path):
    store = DataVersionStore(tmp_path / 'store')
    with pytest.raises(ValueError, match='duplicate source identities'):
        store.update(fact_source(tmp_path, 'duplicate', [('Assets', 'a', '1'), ('Assets', 'a', '2')]))


def test_mixed_provider_version_retains_market_instrument_source(tmp_path):
    source = tmp_path / 'market'
    target = source / 'GATE__BTC_USDT'
    target.mkdir(parents=True)
    pd.DataFrame([dict(open_time=pd.Timestamp('2026-12-01T00:00:00Z'),
                       open='1', high='1', low='1', close='1', volume='1', quote_volume='1')]).to_parquet(
                           target / 'bars_1h.parquet', index=False)
    (source / 'qualification_manifest.json').write_text(json.dumps(dict(
        datasets=['bars_1h'], symbols={'GATE__BTC_USDT': {}},
        source_identity=dict(provider='GATE_PUBLIC', calendar='UTC_CONTINUOUS', quote_volume_unit='USD'))))
    store = DataVersionStore(tmp_path / 'store')
    market = store.update(source)
    mixed = store.update(fact_source(tmp_path, 'facts', [('Assets', 'a', '1')]))
    assert mixed['source_identity']['provider'] == 'MULTIPLE_EXPLICIT_SOURCES'
    hub = DataHub({'mixed': ResearchDataAdapter(store.root, mixed['version_id'])})
    result = hub.read('mixed', 'hourly_bars', symbol='GATE__BTC_USDT', start='2026-12-01', end='2026-12-01')
    assert result.metadata.source_id == 'GATE_PUBLIC'
    assert result.metadata.field_semantics['close']['unit'] == 'USD'
    assert mixed['symbols']['GATE__BTC_USDT']['source_identity'] == market['symbols']['GATE__BTC_USDT']['source_identity']
