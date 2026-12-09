"""Strategy events through the persistent, HTTP-stubbed Demo session."""
from copy import deepcopy
from contextlib import closing
from datetime import timedelta
from decimal import Decimal as D
import json

import pytest

from test_binance_demo_network import NetworkFixture, wired
from test_binance_demo_runtime import MemoryCredentialStore
from factorlab.integrations.binance.client import Response
from factorlab.integrations.binance_futures_trading.demo_cli import open_session
from factorlab.integrations.binance_futures_trading.demo_runtime import DemoRuntime, bind_account, now
from factorlab.integrations.binance_futures_trading.demo_session import (
    DemoSession, demo_account_configuration, observe_demo_account,
)
from factorlab.integrations.binance_futures_trading.fake import NOW, MS
from factorlab.integrations.binance_futures_trading.protocol import Credentials, Environment, SafetyBlocked
from factorlab.integrations.binance_futures_trading.strategy_runtime import DemoStrategyRuntime
from factorlab.trading import OrderType, Side, OrderStatus
from factorlab.trading.control import RiskLimits
from factorlab.trading.paper import Quote
from factorlab.trading.realtime import PersistenceConflict
from factorlab.trading.strategy import ClosedBar, DualMAStrategy


AT = NOW + timedelta(milliseconds=2)


@pytest.fixture
def deployment(tmp_path, monkeypatch, wired):
    original = NetworkFixture.__call__

    def market(self, request, timeout):
        if request.path.endswith('bookTicker'):
            return Response(200, {}, b'{"symbol":"NVDAUSDT","bidPrice":"100","askPrice":"100","time":%d}' % (MS + 2))
        result = original(self, request, timeout)
        if request.path == '/fapi/v3/positionRisk':
            payload = json.loads(result.body)
            for position in payload:
                position.update(positionAmt=str(self.quantity), entryPrice=str(self.entry))
            return Response(200, {}, json.dumps(payload).encode())
        if request.path == '/fapi/v3/account':
            payload = json.loads(result.body)
            for position in payload['positions']:
                del position['entryPrice']
            return Response(200, {}, json.dumps(payload).encode())
        if request.path.endswith('exchangeInfo'):
            payload = json.loads(result.body)
            payload['symbols'][0]['timeInForce'] = ['GTC']
            for rule in payload['symbols'][0]['filters']:
                if rule['filterType'] == 'MIN_NOTIONAL':
                    rule['notional'] = '1'
            return Response(200, {}, json.dumps(payload).encode())
        return result

    monkeypatch.setattr(NetworkFixture, '__call__', market)
    monkeypatch.setattr(DemoSession, '_now', lambda self: AT)
    store = MemoryCredentialStore()
    credential = Credentials('demo-key', 'demo-secret', Environment.DEMO)
    facts, _ = observe_demo_account(credential)
    binding = bind_account(store, credential, facts, demo_account_configuration(facts))
    with closing(DemoRuntime(tmp_path)) as runtime:
        campaign = runtime.start(binding, seconds=900, orders=3, max_loss=D('1'),
            opening_equity=D('1000'), stop_epoch=runtime.stop_epoch(), started_at=now())
    return tmp_path, store, campaign, wired[0]


@pytest.mark.parametrize('migrate', [False, True])
def test_continuous_session_journals_preserve_history_beyond_lifetime_limits(deployment, migrate):
    from dataclasses import replace

    root, store, campaign, _ = deployment
    counts = dict(GET=0, POST=0, DELETE=0)
    with closing(DemoRuntime(root)) as runtime:
        with open_session(root, store, runtime, counts, campaign=campaign,
                          continuous=not migrate) as (session, expect):
            runner = runner_for(session, expect, campaign)
            bars(runner)
            runner.quote(Quote('NVDAUSDT', D(100), AT))
            identity = session.gateway.state.runtime['last_order']['client_order_id']
            journals = (session.adapter.store, session.controller.store)
            before = deepcopy(session.controller.store.load().orders)
            events = [list(journal.db.execute('SELECT id,payload FROM events ORDER BY rowid'))
                      for journal in journals]
            assert all(journal.continuous_capacity is (not migrate) for journal in journals)
        with open_session(root, store, runtime, counts, campaign=campaign,
                          continuous=True) as (session, expect):
            journals = (session.adapter.store, session.controller.store)
            assert all(journal.continuous_capacity for journal in journals)
            assert session.recover()['reconciled']
            assert session.controller.store.load().orders == before
            assert session.adapter.order(identity).intent == before[identity].snapshot.intent
            for journal, history in zip(journals, events):
                assert all(journal.event_payload(key) == payload for key, payload in history)
            record, _ = session.adapter._load(identity)
            with session.adapter.store.transaction():
                for i in range(1001):
                    intent = replace(record.snapshot.intent, client_order_id=f'historical-rejected-{i}')
                    snapshot = replace(record.snapshot, intent=intent, status=OrderStatus.REJECTED,
                                       exchange_order_id=None)
                    session.adapter._save(replace(record, snapshot=snapshot), D(0))
            assert session.recover()['reconciled']
            for journal in journals:
                with journal.transaction():
                    for i in range(10001):
                        journal.record_metadata(f'capacity-test:{i}', dict(index=i))
            assert len(session.controller.store.load().orders) == 1002
            session.cancel(identity)
            assert session.recover()['reconciled']
            next_identity = campaign['prefix'] + '-after-capacity'
            expect(next_identity, Side.BUY, D('.01'))
            session.submit_limit(next_identity, Side.BUY, D('.01'))
            assert session.recover()['reconciled']
            expected = deepcopy(session.controller.store.load().orders)
            histories = [list(journal.db.execute('SELECT id,payload FROM events ORDER BY rowid'))
                         for journal in journals]
        # The persisted marker must survive an ordinary management-session reopen.
        with open_session(root, store, runtime, counts, campaign=campaign) as (session, _):
            journals = (session.adapter.store, session.controller.store)
            assert all(journal.continuous_capacity for journal in journals)
            assert session.recover()['reconciled']
            assert session.controller.store.load().orders == expected
            assert session.adapter.order(next_identity).intent == expected[next_identity].snapshot.intent
            for journal, history in zip(journals, histories):
                assert list(journal.db.execute('SELECT id,payload FROM events ORDER BY rowid')) == history
                journal.record_metadata('after-restart', True)
            assert session.recover()['reconciled']
            assert session.adapter.order(identity).intent.client_order_id == identity
        assert counts['POST'] == runtime.post_count(campaign['id']) == 2


def test_noncontinuous_session_journals_keep_default_limits(deployment):
    from dataclasses import replace

    root, store, campaign, _ = deployment
    with closing(DemoRuntime(root)) as runtime:
        with open_session(root, store, runtime, dict(GET=0, POST=0, DELETE=0),
                          campaign=campaign) as (session, expect):
            runner = runner_for(session, expect, campaign)
            bars(runner)
            runner.quote(Quote('NVDAUSDT', D(100), AT))
            for journal in (session.adapter.store, session.controller.store):
                assert not journal.continuous_capacity
                assert (journal.max_orders, journal.max_events) == (1000, 10000)
                state = deepcopy(session.controller.store.load())
                record = next(iter(state.orders.values()))
                for i in range(1001):
                    key = f'bounded-{i}'
                    intent = replace(record.snapshot.intent, client_order_id=key)
                    state.orders[key] = replace(record, snapshot=replace(record.snapshot, intent=intent))
                with pytest.raises(ValueError, match='order storage budget exhausted'):
                    journal.save(state)
                with journal.transaction():
                    count = journal.db.execute('SELECT count(*) FROM events').fetchone()[0]
                    for i in range(10000 - count):
                        journal.record_metadata(f'bounded-event:{i}', True)
                with pytest.raises(ValueError, match='event storage budget exhausted'):
                    journal.record_metadata('over-limit', True)


def runner_for(session, expect, campaign):
    runner = DemoStrategyRuntime(session, DualMAStrategy(max_weight=D('.004')),
        client_id_prefix=campaign['prefix'] + '-', expect=expect)
    runner.recover()
    return runner


def bars(runner):
    start = NOW - timedelta(hours=21)
    for i in range(21):
        price = D(100 if i < 20 else 110)
        opened = start + timedelta(hours=i)
        bar = ClosedBar('NVDAUSDT', opened, opened + timedelta(hours=1),
            price, price, price, price, D(100), 3600, 'BINANCE_USDM_PUBLIC_REST')
        runner.closed_bar(bar)
    return bar


def test_restart_restores_only_explicitly_registered_dynamic_instruments(deployment):
    from factorlab.trading.paper import Instrument
    root, store, campaign, _ = deployment
    counts = dict(GET=0, POST=0, DELETE=0)
    with closing(DemoRuntime(root)) as runtime:
        with open_session(root, store, runtime, counts, campaign=campaign) as (session, _):
            session.controller.store.record_metadata('demo:instance:btc', dict(
                binding=dict(account_id=session.adapter.account_id), symbols=['BTCUSDT']))
            session.controller._atomic(lambda: session.gateway.state.instruments.update(
                BTCUSDT=Instrument('BTCUSDT', 'USDT')))
        with open_session(root, store, runtime, counts, campaign=campaign) as (session, _):
            assert set(session.gateway.state.instruments) == {'NVDAUSDT', 'BTCUSDT'}
            assert session.shared_account
            session.controller._atomic(lambda: session.gateway.state.instruments.update(
                ETHUSDT=Instrument('ETHUSDT', 'USDT')))
        with pytest.raises(SafetyBlocked, match='unexpected shared account instrument'):
            with open_session(root, store, runtime, counts, campaign=campaign):
                pass
    assert counts['POST'] == counts['DELETE'] == 0


def test_rest_book_quote_redelivery_preserves_pending_and_restart(deployment, monkeypatch):
    root, store, campaign, fake = deployment
    counts = dict(GET=0, POST=0, DELETE=0)
    event = Quote('NVDAUSDT', D(100), AT)
    book_at = AT + timedelta(milliseconds=1)
    prepare = DemoSession.prepare_limit_book

    def newer_book(self):
        return dict(prepare(self), time_utc=book_at)

    monkeypatch.setattr(DemoSession, 'prepare_limit_book', newer_book)
    with closing(DemoRuntime(root)) as runtime:
        with open_session(root, store, runtime, counts, campaign=campaign) as (session, expect):
            runner = runner_for(session, expect, campaign)
            bars(runner)
            monkeypatch.setattr(session, '_now', lambda: book_at)
            monkeypatch.setattr(session.gateway, 'clock', lambda: book_at)
            monkeypatch.setattr(session.controller, 'clock', lambda: book_at)
            runner.quote(event)
            key = session.gateway.state.runtime['last_order']['client_order_id']
            assert session.gateway.state.quotes['NVDAUSDT'].observed_at == book_at
            before = deepcopy(session.gateway.state)
            # The transaction must use the persisted book, not this stale projection.
            session.gateway.state.quotes['NVDAUSDT'] = event
            for _ in range(2):
                assert runner.quote(event) is None
                assert session.gateway.state == before
            with monkeypatch.context() as patch:
                def unexpected_write(quote):
                    pytest.fail('duplicate quote must not call set_quote')
                patch.setattr(session.gateway, 'set_quote', unexpected_write)
                assert runner.quote(before.quotes['NVDAUSDT']) is None
                assert session.gateway.state == before
            assert counts['POST'] == runtime.post_count(campaign['id']) == 1
            fake.trade_update(key, str(session.adapter.order(key).intent.quantity))
            assert runner.recover().reconciled
    with closing(DemoRuntime(root)) as runtime:
        with open_session(root, store, runtime, counts, campaign=campaign) as (session, expect):
            runner = runner_for(session, expect, campaign)
            signal = dict(session.gateway.state.runtime['last_signal'],
                signal_id='after-rest-book', direction='SELL', target_weight=D(0))
            session.controller._atomic(lambda: session.gateway.state.runtime.update(pending=signal))
            before = deepcopy(session.gateway.state)
            assert runner.quote(event) is None
            assert session.gateway.state == before
            assert session.gateway.state.runtime['last_order']['client_order_id'] == key
            assert counts['POST'] == 1
            with pytest.raises(PersistenceConflict, match='quote identity conflict'):
                runner.quote(Quote('NVDAUSDT', D(101), book_at))
            assert session.gateway.state == before
            newer = book_at + timedelta(milliseconds=1)
            monkeypatch.setattr(session, 'prepare_limit_book', lambda: dict(
                bidPrice=D(100), askPrice=D(100), time_utc=newer))
            monkeypatch.setattr(session, '_now', lambda: newer)
            monkeypatch.setattr(session.gateway, 'clock', lambda: newer)
            monkeypatch.setattr(session.controller, 'clock', lambda: newer)
            runner.quote(Quote('NVDAUSDT', D(100), newer))
            exit_key = session.gateway.state.runtime['last_order']['client_order_id']
            assert exit_key != key
            assert session.adapter.order(exit_key).intent.reduce_only
            assert counts['POST'] == runtime.post_count(campaign['id']) == 2


@pytest.mark.parametrize('lost_reply', [False, True])
def test_persistent_session_strategy_restart(deployment, lost_reply):
    root, store, campaign, fake = deployment
    counts = dict(GET=0, POST=0, DELETE=0)
    with closing(DemoRuntime(root)) as runtime:
        with open_session(root, store, runtime, counts, campaign=campaign) as (session, expect):
            runner = runner_for(session, expect, campaign)
            bar = bars(runner)
            fake.timeout_next = lost_reply
            runner.quote(Quote('NVDAUSDT', D(100), AT))
            outcome = session.gateway.state.runtime['last_order']
            key = outcome['client_order_id']
            intent = session.adapter.order(key).intent
            assert intent.order_type is OrderType.LIMIT and intent.limit_price == D(100)
            assert intent.side is Side.BUY and not intent.reduce_only
            assert intent.quantity <= D('.04')
            assert runtime.post_count(campaign['id']) == counts['POST'] == 1
            posted = next(params for method, path, params in fake.calls if method == 'POST')
            assert posted['type'] == ['LIMIT'] and posted['timeInForce'] == ['GTC']
            assert session.adapter.order(key).reconcile_required is lost_reply
            assert runner.quote(Quote('NVDAUSDT', D(100), AT)) is None
            fake.trade_update(key, '.01')
            assert runner.recover().reconciled
            assert session.controller.account().positions[0].quantity == D('.01')
            assert not runner.closed_bar(bar)
            # An active partial order prevents a different signal from submitting.
            pending = dict(session.gateway.state.runtime['last_signal'], signal_id='while-partial')
            session.controller._atomic(lambda: session.gateway.state.runtime.update(pending=pending))
            assert runner.quote(Quote('NVDAUSDT', D(100), AT)) is None
            fake.trade_update(key, str(intent.quantity - D('.01')))
    with closing(DemoRuntime(root)) as runtime:
        with open_session(root, store, runtime, counts, campaign=campaign) as (session, expect):
            runner = runner_for(session, expect, campaign)
            assert session.controller.account().positions[0].quantity == intent.quantity
            assert session.controller.account().assets[0].total == fake.cash
            assert runtime.post_count(campaign['id']) == counts['POST'] == 1
            assert not runner.closed_bar(bar)
            # Redelivery of the original signal cannot allocate another identity.
            signal = session.gateway.state.runtime['last_signal']
            session.controller._atomic(lambda: session.gateway.state.runtime.update(pending=signal))
            assert runner.quote(Quote('NVDAUSDT', D(100), AT)) is None
            assert counts['POST'] == 1
            runner.pause()
            assert runner.recover().reconciled
            assert session.gateway.state.runtime['status'] == 'PAUSED'
            runner.resume()
            close = dict(signal, signal_id='close-long', direction='SELL', target_weight=D(0))
            session.controller._atomic(lambda: session.gateway.state.runtime.update(pending=close))
            if lost_reply:
                with pytest.raises(SafetyBlocked, match='stopped or expired'):
                    runner.quote(Quote('NVDAUSDT', D(100), AT))
                runner.stop()
                assert session.controller.account().positions[0].quantity == intent.quantity
                assert counts['POST'] == runtime.post_count(campaign['id']) == 1
                return
            runner.quote(Quote('NVDAUSDT', D(100), AT))
            exit_key = session.gateway.state.runtime['last_order']['client_order_id']
            sell = session.adapter.order(exit_key).intent
            assert sell.side is Side.SELL and sell.reduce_only and sell.quantity == intent.quantity
            fake.trade_update(exit_key, str(sell.quantity))
            assert runner.recover().reconciled
            assert not session.controller.account().positions
            assert counts['POST'] == runtime.post_count(campaign['id']) == 2
            runner.stop()
            assert runner.recover().reconciled
            assert session.gateway.state.runtime['status'] == 'STOPPED'
            with pytest.raises(SafetyBlocked, match='stopped'):
                runner.resume()


def test_decision_survives_failure_before_submission(deployment, monkeypatch):
    root, store, campaign, fake = deployment
    counts = dict(GET=0, POST=0, DELETE=0)
    with closing(DemoRuntime(root)) as runtime:
        with open_session(root, store, runtime, counts, campaign=campaign) as (session, expect):
            runner = runner_for(session, expect, campaign)
            bar = bars(runner)
            def interrupt(*args, **kwargs):
                assert not session.controller.store.db.in_transaction
                raise RuntimeError('interrupted after durable decision')
            monkeypatch.setattr(session, 'submit_intent', interrupt)
            with pytest.raises(RuntimeError, match='durable decision'):
                runner.quote(Quote('NVDAUSDT', D(100), AT))
            key = session.gateway.state.runtime['last_order']['client_order_id']
    with closing(DemoRuntime(root)) as runtime:
        with open_session(root, store, runtime, counts, campaign=campaign) as (session, expect):
            runner = runner_for(session, expect, campaign)
            assert not runner.closed_bar(bar)
            assert runner.quote(Quote('NVDAUSDT', D(100), AT)) is None
            assert session.gateway.state.runtime['last_order']['client_order_id'] == key
            assert counts['POST'] == runtime.post_count(campaign['id']) == 0


@pytest.mark.parametrize('block', ['stale', 'disconnect', 'pause', 'stop', 'risk', 'reject'])
def test_session_strategy_blocks_and_rejections(deployment, block):
    root, store, campaign, fake = deployment
    counts = dict(GET=0, POST=0, DELETE=0)
    with closing(DemoRuntime(root)) as runtime:
        with open_session(root, store, runtime, counts, campaign=campaign) as (session, expect):
            runner = runner_for(session, expect, campaign)
            bars(runner)
            quote = Quote('NVDAUSDT', D(100), AT)
            if block == 'stale':
                quote = Quote('NVDAUSDT', D(100), AT - timedelta(seconds=6))
            elif block == 'disconnect':
                runner.disconnect()
            elif block == 'pause':
                runner.pause()
            elif block == 'stop':
                runner.stop()
            elif block == 'risk':
                session.controller.limits = RiskLimits(D('1'), D('1'), D('1'), 10)
            elif block == 'reject':
                fake.response_next = Response(400, {}, b'{"code":-2010,"msg":"synthetic rejection"}')
            runner.quote(quote)
            if block == 'reject':
                key = session.gateway.state.runtime['last_order']['client_order_id']
                assert session.adapter.order(key).status is OrderStatus.REJECTED
                assert counts['POST'] == runtime.post_count(campaign['id']) == 1
                assert runner.quote(quote) is None
                assert counts['POST'] == 1
            else:
                assert counts['POST'] == runtime.post_count(campaign['id']) == 0
            if block == 'risk':
                assert session.gateway.state.runtime['last_order']['kind'] == 'TARGET_REJECTED'
            if block == 'disconnect':
                assert runner.recover().reconciled
                runner.quote(Quote('NVDAUSDT', D(100), AT))
                assert counts['POST'] == 1


def test_consumed_authorization_is_not_reset_by_strategy_restart(deployment):
    root, store, campaign, fake = deployment
    counts = dict(GET=0, POST=0, DELETE=0)
    for index in range(3):
        with closing(DemoRuntime(root)) as runtime:
            with open_session(root, store, runtime, counts, campaign=campaign) as (session, expect):
                runner = runner_for(session, expect, campaign)
                if index == 0:
                    bars(runner)
                else:
                    signal = dict(session.gateway.state.runtime['last_signal'], signal_id='budget-' + str(index),
                        target_weight=D(0) if index == 1 else D('.004'))
                    session.controller._atomic(lambda: session.gateway.state.runtime.update(pending=signal))
                runner.quote(Quote('NVDAUSDT', D(100), AT))
                key = session.gateway.state.runtime['last_order']['client_order_id']
                fake.trade_update(key, str(session.adapter.order(key).intent.quantity))
                assert runner.recover().reconciled
                assert runtime.post_count(campaign['id']) == counts['POST'] == index + 1
    with closing(DemoRuntime(root)) as runtime:
        with open_session(root, store, runtime, counts, campaign=campaign) as (session, expect):
            runner = runner_for(session, expect, campaign)
            signal = dict(session.gateway.state.runtime['last_signal'], signal_id='budget-exhausted', target_weight=D(0))
            session.controller._atomic(lambda: session.gateway.state.runtime.update(pending=signal))
            with pytest.raises(SafetyBlocked, match='plan total order limit|budget exhausted'):
                runner.quote(Quote('NVDAUSDT', D(100), AT))
            assert runtime.post_count(campaign['id']) == counts['POST'] == 3
            assert runner.quote(Quote('NVDAUSDT', D(100), AT)) is None
