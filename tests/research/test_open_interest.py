"""Realistic acquisition-time counterexamples and optional version compatibility."""
from io import BytesIO
import json
from zipfile import ZipFile

import pandas as pd
import pytest

from factorlab.data.hub import DataHub
from factorlab.data.hub.research import ResearchDataAdapter
from factorlab.integrations.binance.client import Response
from factorlab.research.cross_sectional_data import ResearchPanel, load_public_panel, settled_funding
from factorlab.research.data_versions import DataVersionStore, read_partition
from factorlab.research.open_interest import (SOURCE, MetricsArchive, align_observations,
    coverage, normalize_metrics, validate_observations)


def observations(times=('2025-01-01T00:55Z',), values=(10.,), acquired='2025-01-01T00:56Z'):
    return pd.DataFrame(dict(symbol='BTCUSDT', observation_time=pd.to_datetime(list(times), utc=True),
        available_at=pd.Timestamp(acquired), open_interest=list(values), open_interest_notional=100.,
        unit='BASE_ASSET', notional_unit='USDT', source=SOURCE))


def zipped(rows, name='BTCUSDT-metrics-2025-01-01.csv'):
    stream = BytesIO()
    with ZipFile(stream, 'w') as archive:
        archive.writestr(name, 'create_time,symbol,sum_open_interest,sum_open_interest_value\n' + rows)
    return stream.getvalue()


def test_archive_cache_keeps_first_knowledge_and_missing_is_not_zero(tmp_path):
    body = zipped('2025-01-01 00:55:00,BTCUSDT,10,100\n')
    calls = []
    def transport(url, timeout):
        calls.append(url)
        return Response(404 if '2025-01-02' in url else 200, {}, body)
    archive = MetricsArchive(tmp_path, transport=transport, now=lambda: '2025-02-01T00:00:00Z')
    frame, receipt = archive.day('BTCUSDT', '2025-01-01')
    cached, _ = archive.day('BTCUSDT', '2025-01-01')
    assert len(calls) == 1
    assert cached.available_at.equals(frame.available_at)
    assert receipt['acquired_at'] == '2025-02-01T00:00:00Z'
    absent, missing = archive.day('BTCUSDT', '2025-01-02')
    assert absent.empty and missing['status'] == 404
    assert coverage(frame, pd.Timestamp('2025-01-01', tz='UTC'),
                    pd.Timestamp('2025-01-02', tz='UTC'))['missing_rows'] == 287


def test_exact_duplicates_collapse_but_conflicts_fail():
    row = '2025-01-01 00:55:00,BTCUSDT,10,100\n'
    assert len(normalize_metrics(zipped(row + row), 'BTCUSDT', '2025-01-01', '2025-02-01T00:00Z')) == 1
    with pytest.raises(ValueError, match='invalid USD-M'):
        normalize_metrics(zipped(row + row.replace(',10,', ',11,')), 'BTCUSDT', '2025-01-01', '2025-02-01T00:00Z')
    with pytest.raises(ValueError, match='members'):
        normalize_metrics(zipped(row, '../planted.py'), 'BTCUSDT', '2025-01-01', '2025-02-01T00:00Z')


def test_pit_future_publication_exact_ties_and_staleness():
    frame = observations()
    index = pd.to_datetime(['2025-01-01T00:55Z', '2025-01-01T00:56Z',
                            '2025-01-01T01:00Z', '2025-01-01T01:01Z'], utc=True)
    values = align_observations(frame, index)
    assert values.iloc[:2].isna().all()
    assert values.iloc[2] == 10
    assert pd.isna(values.iloc[3])
    late = observations(acquired='2025-02-01T00:00Z')
    assert align_observations(late, index).isna().all()
    assert align_observations(late, index, retrospective=True).iloc[2] == 10


def test_unavailable_newer_row_does_not_hide_available_older_row():
    frame = pd.concat([observations(), observations(('2025-01-01T00:59Z',), (20.,),
                                                       '2025-01-01T01:05Z')])
    index = pd.to_datetime(['2025-01-01T01:00Z'], utc=True)
    assert align_observations(frame, index).iloc[0] == 10
    assert align_observations(frame, index, retrospective=True).iloc[0] == 20


def test_panel_bar_open_label_is_after_close_decision():
    index = pd.to_datetime(['2025-01-01T00:00Z', '2025-01-01T01:00Z'], utc=True)
    panel = ResearchPanel({'BTCUSDT': pd.DataFrame({'close': [1., 2.]}, index=index)},
                          {}, {}, [], open_interest={'BTCUSDT': observations()})
    result = panel.oi_field(index)
    assert result.BTCUSDT.iloc[0] == 10
    assert pd.isna(result.BTCUSDT.iloc[1])
    panel.funding = {'BTCUSDT': pd.DataFrame({'timestamp': pd.to_datetime(
        ['2025-01-01T00:00Z', '2025-01-01T01:00Z'], utc=True), 'rate': [0.001, 0.1]})}
    known, _ = settled_funding(panel, index[:1])
    assert known.BTCUSDT.iloc[0] == 0.001


def publish_source(tmp_path, name, frame, *, bars=False):
    root = tmp_path / name
    directory = root / 'BTCUSDT'
    directory.mkdir(parents=True)
    frame.to_parquet(directory / 'open_interest.parquet', index=False)
    if bars:
        row = {'open_time': pd.to_datetime(['2025-01-01T00:00Z'], utc=True)}
        row.update({field: [1.] for field in ['open', 'high', 'low', 'close', 'volume',
            'quote_volume', 'taker_buy_volume', 'taker_buy_quote_volume']})
        pd.DataFrame(row).to_parquet(directory / 'bars_1h.parquet', index=False)
        pd.DataFrame({'funding_time': pd.to_datetime([], utc=True), 'funding_rate': [],
                      'mark_price': []}).to_parquet(directory / 'funding.parquet', index=False)
    datasets = ['bars_1h', 'funding', 'open_interest'] if bars else ['open_interest']
    (root / 'qualification_manifest.json').write_text(json.dumps(
        {'datasets': datasets, 'symbols': {'BTCUSDT': {'errors': []}}}))
    return root


def test_versions_revision_pinning_optional_dataset_and_hub_pit(tmp_path):
    store = DataVersionStore(tmp_path / 'store')
    first = store.update(publish_source(tmp_path, 'first', observations(), bars=True))
    revised = observations(values=(20.,), acquired='2025-02-01T00:00Z')
    second = store.update(publish_source(tmp_path, 'second', revised))
    assert second['change_kind'] == 'revision'
    assert second['parent_version'] == first['version_id']
    assert load_public_panel(store.root).bars['BTCUSDT'].close.iloc[0] == 1
    assert load_public_panel(store.root, first['version_id']).open_interest['BTCUSDT'].open_interest.iloc[0] == 10
    assert store.check()['version_id'] == second['version_id']
    hub = DataHub({'research': ResearchDataAdapter(store.root, first['version_id'])})
    kwargs = dict(symbol='BTCUSDT', start='2025-01-01', end='2025-01-01')
    assert hub.read('research', 'open_interest', **kwargs, knowledge_as_of='2025-01-01T00:56Z').data.empty
    result = hub.read('research', 'open_interest', **kwargs, knowledge_as_of='2025-01-01T01:00Z')
    assert result.data.open_interest.iloc[0] == 10
    assert result.metadata.data_version == first['version_id']
    latest = DataHub({'research': ResearchDataAdapter(store.root)})
    assert latest.read('research', 'open_interest', **kwargs, knowledge_as_of='2025-01-01T01:00Z').data.empty


def test_oi_append_keeps_market_partitions_and_measures_gaps(tmp_path):
    store = DataVersionStore(tmp_path / 'store')
    first = store.update(publish_source(tmp_path, 'first', observations(), bars=True))
    incoming = observations(('2025-01-01T01:55Z',), (20.,), '2025-01-01T01:56Z')
    second = store.update(publish_source(tmp_path, 'append', incoming))
    assert second['change_kind'] == 'append'
    assert second['partitions']['BTCUSDT/bars_1h/2025-01'] == first['partitions']['BTCUSDT/bars_1h/2025-01']
    assert second['open_interest_coverage']['BTCUSDT']['missing_rows'] == 11
    panel = load_public_panel(store.root)
    assert len(panel.open_interest['BTCUSDT']) == 2
    assert len(load_public_panel(store.root, first['version_id']).open_interest['BTCUSDT']) == 1


def test_reacquisition_without_value_change_retains_first_available_at(tmp_path):
    store = DataVersionStore(tmp_path / 'store')
    first = store.update(publish_source(tmp_path, 'first', observations()))
    second = store.update(publish_source(tmp_path, 'again', observations(acquired='2025-02-01T00:00Z')))
    key = 'BTCUSDT/open_interest/2025-01'
    assert first['partitions'][key] == second['partitions'][key]
    frame = read_partition(store.root, second['partitions'][key])
    assert frame.available_at.iloc[0] == pd.Timestamp('2025-01-01T00:56Z')
    assert second['open_interest_coverage']['BTCUSDT']['observed_rows'] == 1
    assert second['dataset_sources']['open_interest']['notional_unit'] == 'USDT'


def test_requested_grid_includes_leading_and_trailing_absence():
    frame = observations()
    result = coverage(frame, pd.Timestamp('2025-01-01T00:45Z'), pd.Timestamp('2025-01-01T01:10Z'))
    assert result['expected_rows'] == 5
    assert result['missing_rows'] == 4
    assert result['gap_ranges'] == [
        ['2025-01-01T00:45:00+00:00', '2025-01-01T00:55:00+00:00'],
        ['2025-01-01T01:00:00+00:00', '2025-01-01T01:10:00+00:00']]


def test_invalid_unit_and_future_knowledge_rejected():
    for field, value in [('unit', 'CONTRACTS'), ('notional_unit', 'USD'),
                         ('available_at', pd.Timestamp('2024-01-01', tz='UTC'))]:
        frame = observations()
        frame[field] = value
        with pytest.raises(ValueError, match='invalid USD-M'):
            validate_observations(frame, 'BTCUSDT')
