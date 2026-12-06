import pandas as pd
import pytest
from factorlab.data.exchange_history import Contract, HOUR, collect_history, normalize, probe_open_interest


def contract(venue, linear=True):
    return Contract(venue, {'okx': 'BTC-USDT-SWAP', 'gate': 'BTC_USDT', 'bitget': 'BTCUSDT'}[venue], 'BTC', 'USDT', 'USDT', linear, '0.01' if linear else '100', 'BTC' if linear else 'USDT')


class Client:
    def __init__(self, *pages):
        self.pages = iter(pages)
        self.calls = []

    def get(self, endpoint, params, **kwargs):
        self.calls.append((endpoint, params, kwargs))
        page = next(self.pages)
        if isinstance(page, Exception):
            raise page
        return page


def test_okx_confirm_and_native_units():
    c = contract('okx')
    rows = [[0, '10', '12', '9', '11', '100', '1', '11', '1'],
            [HOUR, '10', '12', '9', '11', '100', '1', '11', '0']]
    frame = normalize(c, 'bars_1h', rows, 0, 2 * HOUR, 2 * HOUR)
    assert len(frame) == 1
    assert frame.iloc[0].volume == '1'
    assert frame.iloc[0].quote_volume == '11'
    assert str(frame.open_time.dt.tz) == 'UTC'


@pytest.mark.parametrize('linear,base,quote', [(True, '0.10', None), (False, None, '1000')])
def test_gate_contract_units_without_estimated_volume(linear, base, quote):
    row = dict(t=0, o='10', h='12', l='9', c='11', v=10)
    frame = normalize(contract('gate', linear), 'bars_1h', [row], 0, HOUR, HOUR)
    assert (None if pd.isna(frame.iloc[0].volume) else frame.iloc[0].volume) == base
    assert (None if pd.isna(frame.iloc[0].quote_volume) else frame.iloc[0].quote_volume) == quote


def test_bitget_budget_continues_page_51(tmp_path):
    state = tmp_path / 'continuation.json'
    c = contract('bitget')
    client = Client(*[dict(code='00000', data=[dict(symbol='BTCUSDT', fundingTime=str(99 * HOUR), fundingRate='0.0001')])] * 50)
    frame, status = collect_history(client, c, 'funding', 0, 100 * HOUR, archive=tmp_path, max_pages=50, state_path=state, now=100 * HOUR)
    assert status['status'] == 'partial'
    assert status['cursor'] == 51
    client = Client(dict(code='00000', data=[dict(symbol='BTCUSDT', fundingTime=str(99 * HOUR), fundingRate='0.0001')]),
                    dict(code='00000', data=[]))
    recovered, status = collect_history(client, c, 'funding', 0, 100 * HOUR, archive=tmp_path, max_pages=1, state_path=state, now=100 * HOUR)
    assert client.calls[0][1]['pageNo'] == 1
    assert client.calls[1][1]['pageNo'] == 51
    assert len(recovered) == 1
    assert client.calls[0][2]['cache'] is False
    assert status['status'] == 'completed'
    assert len(frame) == 1


def test_failure_not_coverage_and_replay_cursor(tmp_path):
    c = contract('okx')
    client = Client(dict(code='0', data=[[HOUR, '10', '12', '9', '11', '1', '.01', '.11', '1']]), RuntimeError('budget'))
    path = tmp_path / 'state'
    with pytest.raises(RuntimeError):
        collect_history(client, c, 'bars_1h', 0, 2 * HOUR, archive=tmp_path, max_pages=2, state_path=path, now=2 * HOUR)
    import json
    state = json.loads(path.read_text())
    assert state['status'] == 'failed' and state['cursor'] == 2 * HOUR
    assert state['coverage'] == []


def test_listing_no_data_and_probe(tmp_path):
    c = Contract('gate', 'BTC_USDT', 'BTC', 'USDT', 'USDT', True, '.01', 'BTC', listing_time=HOUR)
    _, status = collect_history(Client([]), c, 'bars_1h', 0, 2 * HOUR, archive=tmp_path, max_pages=1, state_path=tmp_path / 'state', now=2 * HOUR)
    assert status['status'] == 'no_data'
    assert status['coverage'] == [[HOUR, 2 * HOUR]]
    client = Client([dict(time=100, open_interest=20)])
    report = probe_open_interest(client, c, archive=tmp_path)
    assert len(client.calls) == 1 and report['response_json_bytes'] > 0


def test_shifted_funding_head_restarts_and_retains_staged_rows(tmp_path):
    path = tmp_path / 'state'
    c = contract('bitget')
    old = dict(symbol='BTCUSDT', fundingTime=str(2 * HOUR), fundingRate='0.0001')
    new = dict(symbol='BTCUSDT', fundingTime=str(3 * HOUR), fundingRate='0.0002')
    collect_history(Client(dict(code='00000', data=[old])), c, 'funding', 0, 4 * HOUR,
                    archive=tmp_path, max_pages=1, state_path=path, now=4 * HOUR)
    client = Client(dict(code='00000', data=[new, old]), dict(code='00000', data=[new, old]),
                    dict(code='00000', data=[]))
    frame, status = collect_history(client, c, 'funding', 0, 4 * HOUR,
        archive=tmp_path, max_pages=2, state_path=path, now=4 * HOUR)
    assert [call[1]['pageNo'] for call in client.calls] == [1, 1, 2]
    assert status['status'] == 'completed' and len(frame) == 2


def test_bitget_hour_endpoint_uses_aligned_exclusive_cursor(tmp_path):
    client = Client(dict(code='00000', data=[]))
    collect_history(client, contract('bitget'), 'bars_1h', 0, HOUR,
        archive=tmp_path, max_pages=1, state_path=tmp_path / 'state', now=HOUR)
    assert client.calls[0][1]['endTime'] == str(HOUR)


def test_bitget_completed_hour_cutoff():
    row = [HOUR, '10', '12', '9', '11', '.2', '2.2']
    assert normalize(contract('bitget'), 'bars_1h', [row], 0, 2 * HOUR, HOUR + 1).empty
    with pytest.raises(ValueError):
        normalize(contract('bitget'), 'bars_1h', [[1, *row[1:]]], 0, 2 * HOUR, 2 * HOUR)
