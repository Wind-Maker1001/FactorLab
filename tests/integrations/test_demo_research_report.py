from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace as NS

from factorlab.integrations.binance_futures_trading.demo_research_report import (
    execution_statistics, performance_point,
)
from factorlab.trading import Side

NOW = datetime(2026, 11, 29, tzinfo=timezone.utc)


def test_flow_adjusted_research_drawdown_does_not_count_added_capital_as_profit():
    first = performance_point(dict(observed_at=NOW, nav=D(10), net_capital_flow=D(0)))
    loss = performance_point(dict(observed_at=NOW+timedelta(hours=1), nav=D(9), net_capital_flow=D(0)), first)
    funded = performance_point(dict(observed_at=NOW+timedelta(hours=2), nav=D(19), net_capital_flow=D(10)), loss,
        capital_observations=[(NOW+timedelta(hours=2), D(9), D(10))])
    recovered = performance_point(dict(observed_at=NOW+timedelta(hours=3), nav=D(20), net_capital_flow=D(10)), funded)
    assert loss['return_index'] == funded['return_index'] == D('.9')
    assert recovered['return_index'] == D('.9')*20/19
    assert recovered['max_drawdown'] == D('.1')
    assert recovered['baseline']['nav'] == D(10)
    assert recovered['started_at'] == NOW


def test_partial_confirmations_use_incremental_fills_and_fifo_holding_duration():
    intents = {key:NS(side=side, instrument_id='DOGEUSDT')
        for key,side in [('entry',Side.BUY), ('exit',Side.SELL), ('unfilled',Side.BUY)]}
    def event(key, quantity, hours):
        return NS(client_order_id=key, cumulative_filled_quantity=D(quantity),
                  event_time=NOW+timedelta(hours=hours))
    events = [event('entry', 0, 0), event('entry', 4, 1), event('entry', 10, 2),
        event('entry', 10, 2), event('exit', 0, 3), event('exit', 5, 4),
        event('exit', 10, 5), event('unfilled', 0, 5)]
    partial = execution_statistics(intents, events[:-2], NOW+timedelta(hours=5))
    assert partial['orders_with_fills'] == 2
    assert partial['order_fill_rate'] == D(2)/3
    assert partial['filled_quantity'] == D(15)
    assert partial['closed_holding_seconds'] == D(3600)*D(14)/5
    assert partial['oldest_open_holding_seconds'] == 3*3600
    complete = execution_statistics(intents, events, NOW+timedelta(hours=6))
    assert complete['closed_holding_seconds'] == D(3600)*D(29)/10
    assert complete['oldest_open_holding_seconds'] is None


def test_observations_use_original_capital_and_persist_without_economic_postings(tmp_path, monkeypatch):
    from contextlib import closing
    from factorlab.trading.storage import PaperStore
    from factorlab.integrations.binance_futures_trading import demo_research_report as report
    from factorlab.trading.storage import decode
    import json

    monkeypatch.setattr(report, 'native_orders', lambda *args: {})
    with closing(PaperStore(tmp_path/'portfolio.sqlite3')) as store:
        store.db.execute('CREATE TABLE capital_events (account TEXT, payload TEXT)')
        store.capital_balance = lambda *args: (D(0), D(0), D(0), False)
        risks = [NS(capital=NS(strategy_id=key, capital=D(10), reserved=D(0)), complete=True,
                    nav=D('9.99'), wallet=D('9.99'), occupied=D(0), realized_pnl=D('-.01'),
                    unrealized_pnl=D(0), fees=D('.01'), funding=D(0))
                 for key in ('funding', 'volatility')]
        snapshot = NS(reconciled=True, strategies=risks, allocated=D(20), budget=D(20))
        portfolio = NS(capital=snapshot, drawdown=D('.001'), daily_loss=D('.02'),
                       rolling_loss=None, missing=('rolling_loss',))
        executor = NS(store=store, portfolio_risk_snapshot=lambda *args,**kwargs: portfolio)
        instances = {}
        for key in ('funding', 'volatility'):
            view = NS(binding=lambda: {}, checkpoint=lambda: {'cycle':dict(generation=0,
                deployment='serialized-native-grid', reason='WAITING_FUNDING_HISTORY')})
            strategy = NS(binding={'configuration':{'lifecycle':'F11_F08'}}, spec=NS(strategy_id=key),
                package_manifest={'evidence':{'research_family':key}})
            instances[key] = (NS(strategy=strategy, package_id=key+'-package', store=view), None)
        funds = dict(walletBalance=D('4999.98'), unrealizedProfit=D(0), availableBalance=D('4999.98'))
        reads = []
        def read_facts(*, sync_funding):
            assert sync_funding is True
            reads.append(sync_funding)
            return NS(usdt=lambda: funds)
        session = NS(_now=lambda: NOW, adapter=NS(account_id='account',
            read_facts=read_facts), controller=NS(store=store),
            gateway=NS(state=NS(orders={})))
        host = NS(session=session, owner=NS(instances=instances,
            execution=NS(store=store, executor=executor)),
            fresh_capital={'official_wallet':D(5000)},
            instance_status={key:{'state':'RUNNING'} for key in instances})
        first = report.observe(host)
        assert first['account']['drawdown'] == D('.001')
        assert first['account']['daily_loss'] == D('.02')
        assert first['account']['risk_missing'] == ['rolling_loss']
        assert first['account']['wallet_reconciliation_residual'] == 0
        assert first['account']['unattributed_cash'] == D(4980)
        assert first['instances']['funding']['baseline']['execution_fees'] == D('.01')
        assert 'deployment' not in first['instances']['funding']['cycle']
        assert store.db.execute('SELECT count(*) FROM events').fetchone()[0] == 1
        assert report.observe(host) == first
        assert store.db.execute('SELECT count(*) FROM events').fetchone()[0] == 1
        session._now = lambda: NOW+timedelta(minutes=1)
        risks[0].nav = risks[0].wallet = D('9.98')
        risks[0].realized_pnl = D('-.02')
        risks[0].fees = D('.02')
        funds['walletBalance'] = D('4999.97')
        second = report.observe(host)
        point = second['instances']['funding']
        assert point['execution_fees']-point['baseline']['execution_fees'] == D('.01')
        assert point['return_index'] == D('9.98')/D('9.99')
        assert second['account']['wallet_reconciliation_residual'] == 0
        del host.research_observation
        assert report.observe(host) == second
        saved = decode(json.loads(store.db.execute('SELECT payload FROM events ORDER BY rowid DESC LIMIT 1').fetchone()[0]))
        assert saved == second
        session._now = lambda: NOW+timedelta(minutes=2)
        risks[0].complete = False
        assert report.observe(host) == second
        assert host.research_observation_status['incomplete_instances'] == ['funding']
        assert host.research_observation_status['reconciled'] is True
        assert host.research_observation_status['risk_missing'] == ['rolling_loss']
        attempts = len(reads)
        session._now = lambda: NOW+timedelta(minutes=2, seconds=30)
        assert report.observe(host) == second
        assert len(reads) == attempts
