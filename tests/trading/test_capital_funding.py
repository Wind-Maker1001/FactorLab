from datetime import timedelta
from decimal import Decimal as D

from factorlab.trading.capital_funding import attribute_funding
from factorlab.trading.contracts import FundingEvent
from factorlab.trading.portfolio_execution import PortfolioExecutor, PortfolioStore
from test_portfolio_allocations import allocate, plan
from test_portfolio_execution import Broker, NOW, run


def payment(when, symbol='AAPL'):
    return FundingEvent(account_id='paper', tran_id='1', symbol=symbol, asset='USDT',
        income_type='FUNDING_FEE', amount=D('-.1'), event_time=when,
        source='official', event_id='funding-1')


def coverage(end):
    return dict(complete=True, covered_from_ms=int((NOW-timedelta(days=1)).timestamp()*1000),
                covered_through_ms=int(end.timestamp()*1000))


def test_historical_funding_owner_is_not_current_symbol_owner(tmp_path):
    store = PortfolioStore(tmp_path / 'funding.sqlite3')
    executor = PortfolioExecutor(Broker(), store, clock=lambda: NOW)
    allocate(executor, 'one', '40')
    allocate(executor, 'two', '60')
    identity = plan(executor, 'one')
    run(executor, identity)
    run(executor, identity)
    when = NOW + timedelta(hours=1)
    event = payment(when)
    result = attribute_funding(store, 'paper', [event, event], coverage(when), when)
    assert dict(result.amounts) == {'one': D('-.1'), 'two': D(0)}
    assert result.complete
    ambiguous = attribute_funding(store, 'paper', [payment(NOW)], coverage(when), when)
    assert not ambiguous.complete
    assert ambiguous.unattributed_events == ('funding-1',)
    unknown = attribute_funding(store, 'paper', [payment(when, 'UNKNOWN')], coverage(when), when)
    assert not unknown.complete
    assert dict(unknown.amounts) == {'one': D(0), 'two': D(0)}
    store.close()


def test_margin_snapshot_uses_authoritative_margin_and_funding_not_cash_notional(tmp_path):
    from dataclasses import replace
    from factorlab.integrations.binance_futures_trading.account import AccountFacts
    from factorlab.trading.contracts import Market

    class MarginBroker(Broker):
        observed = NOW
        def read_account(self):
            account = super().read_account()
            return replace(account, market=Market.BINANCE_USDM, observed_at=self.observed,
                assets=tuple(replace(asset, currency='USDT') for asset in account.assets),
                positions=tuple(replace(position, quote_currency='USDT') for position in account.positions))
        def margin_facts(self):
            positions = tuple(dict(symbol=symbol, positionSide='BOTH', positionAmt=str(quantity),
                entryPrice='10', markPrice='10', initialMargin=str(quantity), unrealizedProfit='0')
                for symbol, quantity in self.positions.items() if quantity)
            return AccountFacts(account_id='paper', observed_at=self.observed, source_complete=True,
                assets=(dict(asset='USDT', walletBalance=str(self.cash), availableBalance=str(self.cash)),),
                positions=positions, risk=positions, open_orders=(), trades=(), income=(), hedge_mode=False)
        def funding_events(self):
            return () if self.observed == NOW else (payment(self.observed),)
        def funding_coverage(self):
            return coverage(self.observed)

    broker = MarginBroker()
    store = PortfolioStore(tmp_path / 'margin.sqlite3')
    executor = PortfolioExecutor(broker, store, quote_currency='USDT', clock=lambda: NOW)
    executor.capital_policy.configure(account_id='paper', currency='USDT', budget=D(100), fee_rate=D(0))
    allocate(executor, 'one', '40')
    executor.capital_policy.bind(account_id='paper', strategy_id='one', instance_id='one', allocation_id='one-cash')
    identity = plan(executor, 'one')
    run(executor, identity)
    run(executor, identity)
    broker.observed = NOW + timedelta(hours=1)
    snapshot = executor.capital_policy.risk_snapshot(executor, 'paper', official_equity=D(100))
    owner = snapshot.strategies[0]
    assert owner.complete
    assert owner.occupied == D(4)
    assert owner.cost_basis == D(40)
    assert owner.funding == D('-.1')
    assert owner.nav == D('39.9')
    broker.funding_coverage = lambda: None
    unknown = executor.capital_policy.risk_snapshot(executor, 'paper', official_equity=D(100)).strategies[0]
    assert not unknown.complete
    assert unknown.funding is unknown.nav is unknown.remaining_budget is None
    store.close()


def test_funding_start_reads_only_plan_timestamp_after_reopen(tmp_path, monkeypatch):
    from factorlab.trading import capital_funding

    path = tmp_path / 'plan-start.sqlite3'
    store = PortfolioStore(path)
    executor = PortfolioExecutor(Broker(), store, clock=lambda: NOW)
    allocate(executor, 'one', '40')
    plan(executor, 'one')
    store.close()
    store = PortfolioStore(path)
    original_decode = capital_funding.decode
    decoded = []

    def timestamp_only(value):
        assert set(value) == {'utc'}
        decoded.append(value)
        return original_decode(value)

    monkeypatch.setattr(capital_funding, 'decode', timestamp_only)
    end = NOW + timedelta(hours=1)
    result = attribute_funding(store, 'paper', [], coverage(end), end)
    assert result.complete
    assert dict(result.amounts) == {'one': D(0)}
    too_late = dict(coverage(end), covered_from_ms=int((NOW + timedelta(seconds=1)).timestamp() * 1000))
    assert not attribute_funding(store, 'paper', [], too_late, end).complete
    assert len(decoded) == 2
    store.close()


def test_recovered_fill_uses_execution_time_and_deduplicates_timely_journal(tmp_path):
    from dataclasses import replace
    from factorlab.trading.contracts import OrderExecution
    from factorlab.trading.storage import dumps, decode
    import json

    store = PortfolioStore(tmp_path / 'recovered.sqlite3')
    executor = PortfolioExecutor(Broker(), store, clock=lambda: NOW)
    allocate(executor, 'one', '40')
    allocate(executor, 'two', '60')
    identity = plan(executor, 'one')
    run(executor, identity)
    run(executor, identity)
    rows = store.db.execute('SELECT event,payload FROM portfolio_confirmations').fetchall()
    filled = next(decode(json.loads(raw)) for _, raw in rows
        if decode(json.loads(raw)).cumulative_filled_quantity)
    quantity = filled.cumulative_filled_quantity
    plan(executor, 'two')
    store.db.execute("UPDATE portfolio_claims SET initial_quantity=? WHERE strategy='two' AND symbol='AAPL'", (str(quantity),))
    settlement = NOW + timedelta(minutes=2)
    activity = OrderExecution('official-1', quantity, quantity * D(10), NOW + timedelta(minutes=1))
    recovered = replace(filled, event_time=NOW + timedelta(minutes=3), event_id='recovered',
        cumulative_filled_notional=quantity * D(10), execution_activities=(activity,))
    store.db.execute('DELETE FROM portfolio_confirmations')
    store.db.execute('INSERT INTO portfolio_confirmations VALUES (?,?,?)', ('paper', recovered.event_id, dumps(recovered)))
    result = attribute_funding(store, 'paper', [payment(settlement)], coverage(settlement), settlement)
    assert dict(result.amounts) == {'one': D('-.05'), 'two': D('-.05')}
    assert result.complete
    store.db.execute('INSERT INTO portfolio_confirmations VALUES (?,?,?)', ('paper', filled.event_id, dumps(filled)))
    repeated = replace(recovered, event_id='recovered-again')
    store.db.execute('INSERT INTO portfolio_confirmations VALUES (?,?,?)', ('paper', repeated.event_id, dumps(repeated)))
    assert attribute_funding(store, 'paper', [payment(settlement)], coverage(settlement), settlement) == result
    boundary = replace(recovered, event_id='boundary', execution_activities=(replace(activity, executed_at=settlement),))
    store.db.execute('DELETE FROM portfolio_confirmations')
    store.db.execute('INSERT INTO portfolio_confirmations VALUES (?,?,?)', ('paper', boundary.event_id, dumps(boundary)))
    ambiguous = attribute_funding(store, 'paper', [payment(settlement)], coverage(settlement), settlement)
    assert not ambiguous.complete
    assert ambiguous.unattributed_events == ('funding-1',)
    store.close()


def test_missing_funding_coverage_is_not_zero_income(tmp_path):
    store = PortfolioStore(tmp_path / 'funding.sqlite3')
    executor = PortfolioExecutor(Broker(), store, clock=lambda: NOW)
    allocate(executor, 'one', '40')
    result = attribute_funding(store, 'paper', [], None, NOW)
    assert not result.complete
    store.close()
