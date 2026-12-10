"""Synthetic immutable stores exercise identity, evidence and event preservation."""
from dataclasses import asdict
from decimal import Decimal
from hashlib import sha256
import json
import shutil

import pandas as pd
import pytest

from factorlab.data.exchange_history import Contract
from factorlab.research.data_versions import DataVersionStore
from factorlab.research.market_economics.data import load_venue


@pytest.fixture(params=['gate', 'bitget'])
def venue_store(tmp_path, request):
    venue = request.param
    contract = Contract(venue, 'BTC_USDT' if venue == 'gate' else 'BTCUSDT',
                        'BTC', 'USDT', 'USDT', True,
                        '0.0001' if venue == 'gate' else '1', 'BTC')
    symbol = contract.instrument_id
    normalized = tmp_path / 'normalized'
    directory = normalized / symbol
    directory.mkdir(parents=True)
    times = pd.to_datetime(['2026-01-31T23:00:00Z', '2026-02-01T01:00:00Z'])
    bars = pd.DataFrame(dict(open_time=times, open=[10., 11.], high=[12., 12.],
                             low=[9., 10.], close=[11., 11.], volume=[1., 2.],
                             quote_volume=[11., 22.], taker_buy_volume=[None, None],
                             taker_buy_quote_volume=[None, None]))
    funding = pd.DataFrame(dict(funding_time=pd.to_datetime([
        '2026-01-31T23:07:00Z', '2026-02-01T00:13:00Z', '2026-02-01T01:42:00Z']),
        funding_rate=[.001, -.002, .003], mark_price=[None, None, None]))
    bars.to_parquet(directory / 'bars_1h.parquet', index=False)
    funding.to_parquet(directory / 'funding.parquet', index=False)
    (directory / 'current_rules.json').write_text(json.dumps(asdict(contract)))
    identity = dict(provider=venue.upper() + '_PUBLIC', calendar='UTC_CONTINUOUS')
    (normalized / 'qualification_manifest.json').write_text(json.dumps(dict(
        symbols={symbol: dict(venue=venue, historical_rules_verified=False)},
        source_identity=identity)))
    row = (dict(name=contract.symbol, quanto_multiplier='0.0001', order_price_round='0.1',
                order_size_min=1, enable_decimal=False) if venue == 'gate' else
           dict(symbol=contract.symbol, priceEndStep='5', pricePlace='2',
                sizeMultiplier='0.0001', minTradeNum='0.0002', minTradeUSDT='5'))
    payload = row if venue == 'gate' else dict(code='00000', data=[row])
    receipts = normalized / 'receipts'
    (receipts / 'requests').mkdir(parents=True)
    raw = json.dumps(payload).encode()
    (receipts / 'raw.json').write_bytes(raw)
    endpoint = ('https://api.gateio.ws/api/v4/futures/usdt/contracts/' + contract.symbol
                if venue == 'gate' else 'https://api.bitget.com/api/v2/mix/market/contracts')
    receipt = dict(status=200, endpoint=endpoint,
                   params={} if venue == 'gate' else dict(symbol=contract.symbol, productType='USDT-FUTURES'),
                   acquired_at='2026-02-02T12:00:00+00:00', raw_path='raw.json',
                   sha256=sha256(raw).hexdigest())
    (receipts / 'requests' / 'rules.json').write_text(json.dumps(receipt))
    root = tmp_path / venue
    manifest = DataVersionStore(root).update(normalized)
    return root, manifest['version_id'], symbol, bars, funding


def test_preserves_observations_and_current_only_rules(venue_store):
    root, version, symbol, bars, funding = venue_store
    loaded = load_venue(root, version, symbol)
    pd.testing.assert_frame_equal(loaded.bars.drop(columns='symbol'), bars)
    pd.testing.assert_frame_equal(loaded.funding.drop(columns=['symbol', 'rate_type']), funding)
    pd.testing.assert_series_equal(
        loaded.funding['rate_type'],
        pd.Series(pd.NA, index=funding.index, dtype='string', name='rate_type'),
    )
    assert loaded.qualification['observed_bars'] == 2
    assert loaded.qualification['observed_funding'] == 3
    assert loaded.qualification['mark_price'] == 'ABSENT'
    assert loaded.qualification['historical_rules_verified'] is False
    assert loaded.qualification['version'] == version
    assert loaded.qualification['root'] == root.name
    rules = loaded.current_rules
    assert rules['status'] == 'CURRENT_SNAPSHOT_ONLY'
    assert rules['valid_from'] is None and rules['valid_to'] is None
    assert rules['historical_verified'] is False
    if loaded.contract.venue == 'gate':
        assert rules['lot_size'] == Decimal(1)
        assert rules['tick_size'] == Decimal('.1')
        assert rules['contract_size'] == Decimal('.0001')
        assert rules['quantity_unit'] == 'contracts'
    else:
        assert rules['lot_size'] == Decimal('.0001')
        assert rules['minimum_quantity'] == Decimal('.0002')
        assert rules['tick_size'] == Decimal('.05')
        assert rules['contract_size'] == Decimal(1)
        assert rules['quantity_unit'] == 'base'


def test_portable_store_without_archived_sources(venue_store):
    root, version, symbol, _, _ = venue_store
    shutil.rmtree(root / 'sources')
    loaded = load_venue(root, version, symbol)
    assert len(loaded.bars) == 2 and len(loaded.funding) == 3
    assert loaded.current_rules['status'] == 'UNKNOWN'
    assert loaded.current_rules['evidence'] == ()


def test_tampered_rule_evidence_is_rejected(venue_store):
    root, version, symbol, _, _ = venue_store
    manifest = DataVersionStore(root).manifest(version)
    binding = next(b for b in manifest['raw_bindings'].values() if b['kind'] == 'receipt')
    (root / 'sources' / binding['raw_sha256']).write_bytes(b'{}')
    with pytest.raises(ValueError, match='rule evidence digest mismatch'):
        load_venue(root, version, symbol)


def test_tampered_partition_is_rejected(venue_store):
    root, version, symbol, _, _ = venue_store
    manifest = DataVersionStore(root).manifest(version)
    part = next(iter(manifest['partitions'].values()))
    (root / part['path']).write_bytes(b'invalid')
    with pytest.raises(ValueError, match='partition digest mismatch'):
        load_venue(root, version, symbol)


def test_requires_explicit_version(venue_store):
    root, _, symbol, _, _ = venue_store
    with pytest.raises(ValueError, match='explicit data version'):
        load_venue(root, None, symbol)
