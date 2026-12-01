import sqlite3
from types import SimpleNamespace

import pytest

from factorlab.errors import DataQualityError
from factorlab.integrations.binance_futures_trading.adapter import FuturesAdapter


def order(number, time=10):
    return dict(orderId=number, symbol='BTCUSDT', clientOrderId='exchange-generated',
                price='0', avgPrice='100', origQty='1', executedQty='1', cumQuote='100',
                status='FILLED', timeInForce='IOC', type='MARKET', reduceOnly=True,
                closePosition=False, side='SELL', positionSide='BOTH', stopPrice='0',
                workingType='CONTRACT_PRICE', origType='MARKET', time=time, updateTime=time)


def adapter(db, request):
    db.execute('CREATE TABLE IF NOT EXISTS futures_interventions '
               '(id TEXT PRIMARY KEY,event_time TEXT,payload TEXT)')
    result = FuturesAdapter.__new__(FuturesAdapter)
    result.db, result.account_id = db, 'demo-account'
    result.store = SimpleNamespace(transaction=lambda: db)
    result.client = SimpleNamespace(request=request)
    result._validate_network_identity = lambda: None
    return result


def test_classification_bisection_and_durable_restart(tmp_path):
    calls = []
    def request(method, path, params):
        assert method == 'GET' and path == '/fapi/v1/forceOrders'
        calls.append(dict(params))
        if params['autoCloseType'] == 'ADL':
            return [order(999, 20)] if params['startTime'] <= 20 <= params['endTime'] else []
        return [order(i, i) for i in range(1, 151)
                if params['startTime'] <= i <= params['endTime']][:100]
    path = tmp_path / 'evidence.db'
    with sqlite3.connect(path) as db:
        a = adapter(db, request)
        result = a.force_orders_window(start_time=0, end_time=200, symbol='BTCUSDT')
        assert result['complete'] and result['requests'] == 6
        facts = a.exchange_intervention_facts()
        assert len(facts) == 151
        assert {f.kind for f in facts} == {'LIQUIDATION', 'ADL'}
        assert all(f.amount is None and f.asset is None for f in facts)
        assert all(f.exchange_order_id and f.source == '/fapi/v1/forceOrders' for f in facts)
        coverage = a.force_orders_coverage(symbol='BTCUSDT')
        assert {c['kind'] for c in coverage} == {'LIQUIDATION', 'ADL'}
        assert not a.force_orders_coverage()
        for kind in ('LIQUIDATION', 'ADL'):
            intervals = [c for c in coverage if c['kind'] == kind]
            assert intervals[0]['start_ms'] == 0 and intervals[-1]['end_ms'] == 200
            assert all(left['end_ms'] + 1 == right['start_ms']
                       for left, right in zip(intervals, intervals[1:]))
    with sqlite3.connect(path) as db:
        a = adapter(db, lambda *_: pytest.fail('covered interval fetched again'))
        assert a.force_orders_window(start_time=0, end_time=200, symbol='BTCUSDT')['requests'] == 0
        assert a.exchange_intervention_facts() == facts
    assert all(c['limit'] == 100 and 'startTime' in c and 'endTime' in c for c in calls)


def test_failure_resumes_only_uncovered_category(tmp_path):
    with sqlite3.connect(tmp_path / 'evidence.db') as db:
        a = adapter(db, lambda *args: [order(1)])
        with pytest.raises(DataQualityError, match='budget'):
            a.force_orders_window(start_time=0, end_time=20, max_requests=1)
        calls = []
        def request(method, path, params):
            calls.append(params)
            return [order(2)]
        a.client.request = request
        a.force_orders_window(start_time=0, end_time=20)
        assert [c['autoCloseType'] for c in calls] == ['ADL']
        assert len(a.exchange_intervention_facts()) == 2


def test_duplicate_conflict_and_saturated_millisecond():
    with sqlite3.connect(':memory:') as db:
        a = adapter(db, lambda *_: [order(1), order(1)])
        with pytest.raises(DataQualityError, match='budget'):
            a.force_orders_window(start_time=10, end_time=10, max_requests=1)
        assert len(a.exchange_intervention_facts()) == 1
        a.client.request = lambda *_: [dict(order(1), avgPrice='101')]
        with pytest.raises(DataQualityError, match='identity conflict'):
            a.force_orders_window(start_time=10, end_time=10)
    with sqlite3.connect(':memory:') as db:
        a = adapter(db, lambda *_: [order(i) for i in range(1, 101)])
        with pytest.raises(DataQualityError, match='millisecond saturated'):
            a.force_orders_window(start_time=10, end_time=10)
        assert db.execute('SELECT count(*) FROM futures_force_order_coverage').fetchone()[0] == 0


def test_explicit_refresh_discovers_later_revision():
    with sqlite3.connect(':memory:') as db:
        current = dict(order(1), status='NEW', executedQty='0', cumQuote='0')
        def request(method, path, params):
            return [dict(current)] if params['autoCloseType'] == 'LIQUIDATION' else []
        a = adapter(db, request)
        a.force_orders_window(start_time=0, end_time=20)
        current.update(status='FILLED', executedQty='1', cumQuote='100', updateTime=25)
        assert a.force_orders_window(start_time=0, end_time=20)['requests'] == 0
        assert len(a.exchange_intervention_facts()) == 1
        assert a.force_orders_window(start_time=0, end_time=20, refresh=True)['requests'] == 2
        assert len(a.exchange_intervention_facts()) == 2


@pytest.mark.parametrize('row', [dict(order(1), symbol='ETHUSDT'), order(1, 30),
                               dict(order(1), orderId=True)])
def test_rejects_foreign_or_malformed_evidence(row):
    with sqlite3.connect(':memory:') as db:
        a = adapter(db, lambda *_: [row])
        with pytest.raises((DataQualityError, ValueError)):
            a.force_orders_window(start_time=0, end_time=20, symbol='BTCUSDT')
        assert not a.exchange_intervention_facts()
