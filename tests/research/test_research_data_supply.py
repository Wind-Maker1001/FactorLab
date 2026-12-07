"""Bounded supply plans and the existing immutable publication path."""
import json
from hashlib import sha256

import pytest

from factorlab.experiments import research_data_supply as supply
from factorlab.research.data_versions import DataVersionStore


START = '2024-01-01T00:00:00Z'
END = '2024-01-01T02:00:00Z'
LO = 1704067200000


def requirement(**extra):
    return dict(symbols=['BTCUSDT'], start=START, end=END, datasets=['bars_1h'], **extra)


class FakeClient:
    calls = []

    def __init__(self, *args, **kwargs):
        pass

    def get(self, endpoint, params=None, **kwargs):
        self.calls.append((endpoint, params))
        if endpoint == 'fundingRate':
            return []
        return [[t, '1', '1', '1', '1', '1', t + supply.STEP - 1,
                 '1', 1, '1', '1', '0']
                for t in range(((params['startTime'] + supply.STEP - 1) // supply.STEP) * supply.STEP,
                               params['endTime'] + 1, supply.STEP)]


@pytest.fixture
def transport(monkeypatch):
    FakeClient.calls = []
    monkeypatch.setattr(supply, 'ReusingClient', FakeClient)
    return FakeClient.calls


def test_exact_windows_noop_and_readonly_plan(tmp_path, transport):
    root = tmp_path / 'store'
    plan = supply.plan_supply(root=root, requirements=requirement())
    assert not root.exists()
    assert plan['actions'][0]['start'] == LO
    assert plan['actions'][0]['end'] == LO + 2 * supply.STEP
    first = supply.execute_supply(plan, output=tmp_path / 'first')
    assert first['changed']
    assert {p['symbol'] for _, p in transport} == {'BTCUSDT'}
    assert {endpoint for endpoint, _ in transport} == {'klines'}
    assert transport[0][1]['endTime'] == LO + 2 * supply.STEP - 1
    transport.clear()
    plan = supply.plan_supply(root=root, requirements=requirement())
    assert plan['no_op']
    before = list((root / 'versions').iterdir())
    result = supply.execute_supply(plan, output=tmp_path / 'noop')
    assert not result['changed']
    assert not transport
    assert not (tmp_path / 'noop').exists()
    assert list((root / 'versions').iterdir()) == before


@pytest.mark.parametrize('declared,code', [(['open_time', 'close'], 'STORED_FIELDS_MISSING'),
                                           (None, 'STORED_SCHEMA_UNCONFIRMED')])
def test_existing_time_coverage_does_not_prove_fields(tmp_path, transport, monkeypatch, declared, code):
    root = tmp_path / 'store'
    supply.execute_supply(supply.plan_supply(root=root, requirements=requirement()), output=tmp_path / 'first')
    manifest = DataVersionStore(root).manifest()
    for partition in manifest['partitions'].values():
        if declared is None:
            partition.pop('fields', None)
        else:
            partition['fields'] = declared
    monkeypatch.setattr(DataVersionStore, 'manifest', lambda *args: manifest)
    transport.clear()
    plan = supply.plan_supply(root=root, requirements=requirement(fields=['taker_buy_volume']))
    assert not plan['no_op']
    assert any(item['code'] == code for item in plan['blocked'])
    assert plan['actions'] == []
    with pytest.raises(ValueError, match='blocked'):
        supply.execute_supply(plan, output=tmp_path / 'blocked')
    assert not transport


def test_submillisecond_boundary_is_not_truncated(tmp_path):
    req = requirement()
    req['start'] = '2024-01-01T00:00:00.000001Z'
    with pytest.raises(ValueError, match='millisecond precision'):
        supply.plan_supply(root=tmp_path / 'store', requirements=req)


def test_increment_only_missing_time_and_refuse_stale(tmp_path, transport):
    root = tmp_path / 'store'
    supply.execute_supply(supply.plan_supply(root=root, requirements=requirement()), output=tmp_path / 'first')
    req = requirement()
    req['end'] = '2024-01-01T03:00:00Z'
    plan = supply.plan_supply(root=root, requirements=req)
    assert [(a['start'], a['end']) for a in plan['actions']] == [(LO + 2 * supply.STEP, LO + 3 * supply.STEP)]
    result = supply.execute_supply(plan, output=tmp_path / 'second')
    assert result['parent_version'] == plan['parent_version']
    with pytest.raises(ValueError, match='stale'):
        supply.execute_supply(plan, output=tmp_path / 'stale')
    changed = supply.plan_supply(root=root, requirements=req)
    changed['requirements']['end'] = '2024-01-01T04:00:00Z'
    with pytest.raises(ValueError, match='stale'):
        supply.execute_supply(changed, output=tmp_path / 'modified')


def test_event_empty_response_is_not_regular_gap(tmp_path, transport):
    root = tmp_path / 'store'
    req = requirement()
    req['datasets'] = ['funding']
    supply.execute_supply(supply.plan_supply(root=root, requirements=req), output=tmp_path / 'events')
    plan = supply.plan_supply(root=root, requirements=req)
    assert plan['no_op']
    assert plan['existing_coverage'][0]['observation_missing'] is None
    assert len(transport) == 1


@pytest.mark.parametrize('extra', [dict(fields=['adjusted_close']), dict(purpose='redistribution'),
                                      dict(units={'close': 'USD'}), dict(frequency='1d')])
def test_unmet_constraints_block_not_download(tmp_path, extra):
    plan = supply.plan_supply(root=tmp_path / 'store', requirements=requirement(**extra))
    assert plan['blocked'] and not plan['actions'] and not plan['no_op']


def test_no_fallback_provider_and_explicit_boundary(tmp_path):
    plan = supply.plan_supply(root=tmp_path / 'store', requirements=requirement(), source='ALPACA')
    assert plan['blocked'][0]['code'] == 'SOURCE_EXECUTION_UNAVAILABLE'
    assert not plan['actions']
    with pytest.raises(ValueError, match='end_exclusive'):
        supply.plan_supply(root=tmp_path / 'store', requirements=requirement(end_exclusive=False))


def test_empty_bars_success_is_observation_gap_not_redownload(tmp_path, monkeypatch, transport):
    monkeypatch.setattr(FakeClient, 'get', lambda *args, **kwargs: [])
    root = tmp_path / 'store'
    supply.execute_supply(supply.plan_supply(root=root, requirements=requirement()), output=tmp_path / 'empty')
    plan = supply.plan_supply(root=root, requirements=requirement())
    assert any(b['code'] == 'OBSERVATION_GAP_ALREADY_REQUESTED' for b in plan['blocked'])
    assert not plan['actions']


def test_receipt_replay_publishes_without_http(tmp_path, monkeypatch):
    from factorlab.research import data_update
    root = tmp_path / 'store'
    receipts = root / 'receipts'
    (receipts / 'requests').mkdir(parents=True)
    params = dict(symbol='BTCUSDT', startTime=LO, endTime=LO + 2 * supply.STEP - 1,
                  limit=1000)
    body = b'[]'
    (receipts / 'raw.json').write_bytes(body)
    receipt = dict(status=200, endpoint='fundingRate', params=params,
                   raw_path='raw.json', sha256=sha256(body).hexdigest())
    (receipts / 'requests' / 'funding.json').write_text(json.dumps(receipt))
    class NoHTTP:
        def __init__(self, **kwargs):
            pass
        def get(self, *args, **kwargs):
            pytest.fail('replay must never perform HTTP')
    monkeypatch.setattr(data_update, 'PublicClient', NoHTTP)
    req = requirement()
    req['datasets'] = ['funding']
    result = supply.execute_supply(supply.plan_supply(root=root, requirements=req),
                                   output=tmp_path / 'replay', replay_only=True)
    assert result['changed']
    assert len(result['receipts']) == 1
    assert result['receipts'][0]['raw_sha256'] == sha256(body).hexdigest()


def test_multiple_symbols_request_only_missing_symbol(tmp_path, transport):
    root = tmp_path / 'store'
    supply.execute_supply(supply.plan_supply(root=root, requirements=requirement()), output=tmp_path / 'first')
    req = requirement()
    req['symbols'].append('ETHUSDT')
    plan = supply.plan_supply(root=root, requirements=req)
    assert plan['missing_symbols'] == ['ETHUSDT']
    assert {a['symbol'] for a in plan['actions']} == {'ETHUSDT'}
    transport.clear()
    supply.execute_supply(plan, output=tmp_path / 'second')
    assert {p['symbol'] for _, p in transport} == {'ETHUSDT'}
