from factorlab.integrations.alpaca.models import maintenance_rate, opening_maintenance_per_share
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from factorlab.trading.contracts import (
    AccountSnapshot, AssetBalance, Market, OrderEvent, OrderIntent, OrderSnapshot, OrderStatus as S,
    OrderType, Position, Side,
)
from factorlab.trading.portfolio_execution import (
    ExecutionQuote, InstrumentRules, OrderAbsent, PortfolioExecutor, PortfolioStore,
    SubmissionNotAttempted, OrderRetryEligible,
)

NOW = datetime(2026, 11, 24, 15, tzinfo=timezone.utc)
SYMBOLS = ('AAPL', 'SNDK', 'BA', 'C', 'JPM', 'GE', 'TQQQ', 'QQQ')


class Broker:
    maintenance_rate = staticmethod(maintenance_rate)
    opening_maintenance_per_share = staticmethod(opening_maintenance_per_share)

    def __init__(self, cash=D(100), positions=None):
        self.cash = cash
        self.positions = dict(positions or {})
        self.orders = {}
        self.events = {}
        self.posts = []
        self.queries = []
        self.mode = 'fill'
        self.reserved = D(0)
        self.foreign = ()
        self.crash_after_post = False
        self.absent_after_post = False

    def read_account(self):
        return AccountSnapshot(Market.BINANCE_EQUITY, 'paper',
            (AssetBalance('USD', self.cash, self.reserved),),
            tuple(Position(s, q, D(10), D(10), 'USD') for s, q in self.positions.items() if q),
            tuple(OrderSnapshot(i, self.events[k].status,
                self.events[k].cumulative_filled_quantity) for k, i in self.orders.items()
                if self.events[k].status not in {S.FILLED, S.REJECTED, S.CANCELED}) + self.foreign,
            NOW, True)

    def query_order(self, identity):
        self.queries.append(identity)
        if identity not in self.events or self.absent_after_post:
            raise OrderAbsent(identity)
        return self.events[identity]

    def submit_order(self, intent):
        assert intent.client_order_id not in self.orders
        self.posts.append(intent)
        self.orders[intent.client_order_id] = intent
        if self.mode == 'reject':
            event = self.confirm(intent.client_order_id, D(0), S.REJECTED)
        elif self.mode == 'partial':
            event = self.confirm(intent.client_order_id, intent.quantity / 2, S.PARTIALLY_FILLED)
        elif self.mode == 'pending':
            event = self.confirm(intent.client_order_id, D(0), S.SUBMITTED)
        else:
            event = self.confirm(intent.client_order_id, intent.quantity, S.FILLED)
        if self.crash_after_post:
            raise SystemExit('process died after POST')
        if self.mode == 'timeout':
            raise TimeoutError('response lost')
        return event

    def cancel_order(self, identity):
        return self.confirm(identity, self.events[identity].cumulative_filled_quantity, S.CANCELED)

    def confirm(self, identity, quantity, status):
        intent = self.orders[identity]
        previous = self.events.get(identity)
        delta = quantity - (previous.cumulative_filled_quantity if previous else D(0))
        signed = delta if intent.side == Side.BUY else -delta
        self.positions[intent.instrument_id] = self.positions.get(intent.instrument_id, D(0)) + signed
        self.cash -= signed * intent.limit_price
        assert self.positions[intent.instrument_id] >= 0
        assert self.cash >= 0
        event = OrderEvent(identity, 'broker-' + identity, status, quantity,
            intent.limit_price if delta else None, NOW, 'test broker',
            f'{identity}:{status}:{quantity}', D(0))
        self.events[identity] = event
        return event


class LocalEventWriter:
    def __init__(self, store):
        self.store = store

    def resume(self):
        pass

    def submit(self, event, *, committed_at):
        from factorlab.trading.ledger_reducers import reduce_portfolio_event
        assert not self.store.db.in_transaction
        with self.store.transaction():
            reduce_portfolio_event(self.store.db, event)


def retirement_plan(executor, ids=('retire-a', 'retire-b'), session='retirement'):
    return executor.create(account_id='paper', strategy_id='test', strategy_version='1',
        trading_session=session, weights={}, owned_symbols=['AAPL'], now=NOW,
        concurrent_direct_orders=True,
        direct_orders=[(OrderIntent(Market.BINANCE_EQUITY, 'AAPL', Side.BUY,
            OrderType.LIMIT, D(1), D(10), client_id), D(10)) for client_id in ids])


def test_deadline_uses_late_admission_without_portfolio_risk_config(setup):
    broker, store, executor = setup
    at = NOW
    deadline = NOW + timedelta(seconds=1)
    executor.clock = lambda: at
    identity = create(executor, submission_deadline=deadline.isoformat())
    admitted = []
    def submit(intent, admit):
        nonlocal at
        admitted.append(intent.client_order_id)
        at = deadline
        admit(broker.read_account())
        pytest.fail('expired admission cannot POST')
    broker.submit_risk_checked = submit
    run(executor, identity)
    assert admitted
    assert not broker.posts
    assert 'OUTSIDE_DECISION_WINDOW' in store.plan(identity)['reasons']['AAPL']


def test_existing_plan_can_only_gain_its_original_submission_deadline(setup):
    _, store, executor = setup
    request = dict(account_id='paper', strategy_id='test', strategy_version='1',
        trading_session='deadline', weights={'AAPL': D('.1')}, owned_symbols=['AAPL'], now=NOW)
    plan_id = executor.create(**request)
    deadline = NOW + timedelta(minutes=1)
    assert executor.create(**request, submission_deadline=deadline) == plan_id
    assert store.plan(plan_id)['request']['submission_deadline'] == deadline
    for changed in (dict(request, weights={'AAPL': D('.2')}), request):
        with pytest.raises(ValueError, match='different targets or ownership'):
            executor.create(**changed, submission_deadline=deadline + timedelta(minutes=1))
    with pytest.raises(ValueError, match='different targets or ownership'):
        executor.create(**request)


def test_retire_unsubmitted_freezes_before_get_and_resumes_after_crash(setup):
    broker, store, executor = setup
    identity = retirement_plan(executor)
    other = retirement_plan(executor, ('other',), 'other')
    from factorlab.trading.storage import dumps
    untouched = dumps([store.plan(other), store.orders(other)])
    order = store.portfolio_order('retire-b', plan_id=identity)
    order['attempted'] = True
    with store.transaction():
        store.save_order(order)
    calls = []

    def query(client_id):
        assert store.plan(identity)['stop_reason'] == 'OPERATOR_RETIREMENT'
        calls.append(client_id)
        if client_id == 'retire-b' and len(calls) == 2:
            raise SystemExit('interrupted retirement')
        raise SubmissionNotAttempted(client_id)

    broker.query_order = query
    broker.read_account = lambda: pytest.fail('retirement must not recover account')
    broker.cancel_order = lambda _: pytest.fail('retirement must not cancel remotely')
    with pytest.raises(SystemExit, match='interrupted retirement'):
        executor.retire_unsubmitted(identity, reason='OPERATOR_RETIREMENT')
    assert store.plan(identity)['phase'] == 'WAITING'
    assert not executor.admit_order_attempt(identity, 'retire-b',
                                            event_writer=LocalEventWriter(store))
    result = executor.retire_unsubmitted(identity, reason='RETRY_REASON')
    assert result.phase == 'COMPLETE'
    assert result.rebalance_id == identity
    assert result.order_ids == ('retire-a', 'retire-b')
    assert result.reasons['plan'] == 'OPERATOR_RETIREMENT'
    assert calls == ['retire-a', 'retire-b', 'retire-b']
    assert executor.retire_unsubmitted(identity, reason='RETRY_REASON') == result
    assert len(calls) == 3
    assert dumps([store.plan(other), store.orders(other)]) == untouched
    assert broker.posts == []
    assert store.db.execute('SELECT COUNT(*) FROM portfolio_confirmations').fetchone()[0] == 2


@pytest.mark.parametrize('outcome', ['absent', 'retry', 'timeout', 'connection',
                                     'unknown', 'open', 'partial', 'filled'])
def test_retire_unsubmitted_preserves_unproven_children_and_reservations(setup, outcome):
    from factorlab.trading.storage import dumps
    broker, store, executor = setup
    identity = retirement_plan(executor, ('unproven',))
    order = store.portfolio_order('unproven', plan_id=identity)
    order['attempted'] = True
    with store.transaction():
        store.save_order(order)
    original = dumps(store.orders(identity))
    cash = store.cash_flow('paper', 'test', reserve=True)

    def query(client_id):
        errors = {'absent': OrderAbsent, 'retry': OrderRetryEligible,
                  'timeout': TimeoutError, 'connection': ConnectionError}
        if outcome in errors:
            raise errors[outcome](client_id)
        status = {'unknown': S.UNKNOWN, 'open': S.SUBMITTED,
                  'partial': S.PARTIALLY_FILLED, 'filled': S.FILLED}[outcome]
        return OrderEvent(client_id, 'venue-original', status,
                          D(1) if outcome in {'partial', 'filled'} else D(0),
                          D(10) if outcome in {'partial', 'filled'} else None,
                          NOW, 'venue', 'observation')

    broker.query_order = query
    broker.cancel_order = lambda _: pytest.fail('no remote cancel')
    broker.read_account = lambda: pytest.fail('no account recovery')
    result = executor.retire_unsubmitted(identity, reason='RETIRE')
    assert result.phase == 'WAITING'
    assert dumps(store.orders(identity)) == original
    assert store.cash_flow('paper', 'test', reserve=True) == cash
    assert broker.posts == []
    assert not executor.admit_order_attempt(identity, 'unproven',
                                             event_writer=LocalEventWriter(store))


@pytest.mark.parametrize('status,quantity', [(S.SUBMITTED, D(0)), (S.UNKNOWN, D(0)),
                                               (S.FILLED, D(1)), (S.CANCELED, D(0))])
def test_retire_unsubmitted_does_not_reclassify_existing_venue_states(setup, status, quantity):
    from factorlab.trading.storage import dumps
    broker, store, executor = setup
    identity = retirement_plan(executor, ('observed',))
    order = store.portfolio_order('observed', plan_id=identity)
    order['record'] = replace(order['record'], snapshot=replace(order['record'].snapshot,
        status=status, cumulative_filled_quantity=quantity))
    with store.transaction():
        store.save_order(order)
    original = dumps(store.orders(identity))
    broker.query_order = lambda _: pytest.fail('known venue state is not unsubmitted')
    assert executor.retire_unsubmitted(identity, reason='RETIRE').phase == 'WAITING'
    assert dumps(store.orders(identity)) == original


def test_retire_unsubmitted_does_not_trust_generic_retry_cancellation(setup):
    from factorlab.trading.portfolio_execution import locally_retired
    broker, store, executor = setup
    identity = retirement_plan(executor, ('retry-canceled',))

    def retry(_):
        raise OrderRetryEligible('definite rejection allows retry, not never POSTed')

    broker.query_order = retry
    executor.cancel(identity, 'retry-canceled')
    order = store.portfolio_order('retry-canceled', plan_id=identity)
    assert order['record'].snapshot.status == S.CANCELED
    assert not locally_retired(store.db, store.plan(identity), order)
    assert executor.retire_unsubmitted(identity, reason='RETIRE').phase == 'WAITING'


@pytest.mark.parametrize('writer_backed', [False, True])
@pytest.mark.parametrize('selected', [False, True])
def test_retired_children_do_not_recover_uncertainty_or_reservations(setup, writer_backed, selected):
    from factorlab.trading.storage import dumps
    broker, store, executor = setup
    identity = retirement_plan(executor, ('retired',))

    def never_submitted(_):
        raise SubmissionNotAttempted('durable no-POST evidence')

    broker.query_order = never_submitted
    assert executor.retire_unsubmitted(identity, reason='RETIRE').phase == 'COMPLETE'
    original = dumps(store.orders(identity))
    cash = store.cash_flow('paper', 'test', reserve=True)

    def timeout(_):
        pytest.fail('retired original ID must not be queried again')

    broker.query_order = timeout
    broker.query_orders = lambda _: pytest.fail('retired IDs must not enter batch GET')
    if selected:
        broker.recovery_candidates = lambda account_id, refresh: ([(identity, 'retired')], 'checkpoint')
        broker.commit_recovery = lambda checkpoint: None
    executor.reconcile('paper', event_writer=LocalEventWriter(store) if writer_backed else None)
    assert dumps(store.orders(identity)) == original
    assert store.cash_flow('paper', 'test', reserve=True) == cash
    assert executor.retire_unsubmitted(identity, reason='RETRY').phase == 'COMPLETE'
    assert not executor.admit_order_attempt(identity, 'retired', event_writer=LocalEventWriter(store))


def test_retire_unsubmitted_rejects_empty_reason_and_unknown_plan(setup):
    _, store, executor = setup
    identity = retirement_plan(executor)
    with pytest.raises(ValueError, match='nonempty retirement reason'):
        executor.retire_unsubmitted(identity, reason=' ')
    assert not store.plan(identity).get('stop_reason')
    with pytest.raises(KeyError):
        executor.retire_unsubmitted('missing-plan', reason='RETIRE')


def test_owned_creation_observes_without_sqlite_writer_lock(setup, tmp_path):
    from contextlib import closing
    import sqlite3

    broker, store, executor = setup
    read = broker.read_account
    observed = []

    def account():
        observed.append(store.db.in_transaction)
        with closing(sqlite3.connect(tmp_path / 'portfolio.sqlite', timeout=0)) as contender:
            contender.execute('BEGIN IMMEDIATE')
            contender.rollback()
        return read()

    broker.read_account = account
    intent = OrderIntent(Market.BINANCE_EQUITY, 'AAPL', Side.BUY, OrderType.LIMIT,
                         D(1), D(10), 'owned')
    identity = executor.create(account_id='paper', strategy_id='test', strategy_version='1',
        trading_session='day', weights={}, owned_symbols=['AAPL'], now=NOW,
        direct_orders=[(intent, D(10))], event_writer=LocalEventWriter(store))
    assert observed == [False]
    assert store.portfolio_order('owned')['attempted'] is False
    assert len(store.orders(identity)) == 1
    assert broker.posts == []


def test_owned_creation_retry_does_not_refetch_admission_account(setup):
    broker, store, executor = setup
    intent = OrderIntent(Market.BINANCE_EQUITY, 'AAPL', Side.BUY, OrderType.LIMIT,
                         D(1), D(10), 'owned')
    request = dict(account_id='paper', strategy_id='test', strategy_version='1',
        trading_session='day', weights={}, owned_symbols=['AAPL'], now=NOW,
        direct_orders=[(intent, D(10))], event_writer=LocalEventWriter(store))
    identity = executor.create(**request)

    def unavailable():
        raise ConnectionError('new admission account unavailable')

    broker.read_account = unavailable
    assert executor.create(**request) == identity
    with pytest.raises(ValueError, match='different targets or ownership'):
        executor.create(**{**request, 'strategy_version': 'changed'})
    assert len(store.orders(identity)) == 1
    assert broker.posts == []


def test_owned_creation_failed_admission_leaves_no_outbox(setup):
    broker, store, executor = setup
    intent = OrderIntent(Market.BINANCE_EQUITY, 'AAPL', Side.BUY, OrderType.LIMIT,
                         D(1), D(10), 'owned')

    class FailedWriter(LocalEventWriter):
        def submit(self, event, *, committed_at):
            raise OSError('durable writer unavailable')

    with pytest.raises(OSError, match='durable writer unavailable'):
        executor.create(account_id='paper', strategy_id='test', strategy_version='1',
            trading_session='day', weights={}, owned_symbols=['AAPL'], now=NOW,
            direct_orders=[(intent, D(10))], event_writer=FailedWriter(store))
    assert store.account_orders('paper') == []
    assert store.db.execute('SELECT count(*) FROM portfolio_plans').fetchone()[0] == 0
    assert not store.db.in_transaction
    assert broker.posts == []


@pytest.mark.parametrize('bundled', [False, True])
def test_owned_recovery_batches_canceled_history_and_keeps_late_fills(setup, bundled):
    broker, store, executor = setup
    broker.mode = 'pending'
    identity = create(executor, {'AAPL': D('.5')}, symbols=['AAPL'])
    run(executor, identity)
    original, = broker.posts
    executor.cancel(identity, original.client_order_id)
    calls = []

    def batch(client_ids):
        assert not store.db.in_transaction
        calls.append(tuple(client_ids))
        observations = {client_id: broker.events[client_id] for client_id in client_ids}
        return observations.__getitem__

    def observe():
        return broker.read_account(), batch([original.client_order_id])

    broker.query_orders = batch
    observe = observe if bundled else None
    executor.reconcile('paper', observe=observe, event_writer=LocalEventWriter(store))
    assert calls == [(original.client_order_id,)]
    assert store.holdings('paper', 'test')['AAPL'] == 0
    broker.confirm(original.client_order_id, original.quantity, S.FILLED)
    executor.reconcile('paper', observe=observe, event_writer=LocalEventWriter(store))
    executor.reconcile('paper', observe=observe, event_writer=LocalEventWriter(store))
    assert store.holdings('paper', 'test')['AAPL'] == original.quantity
    assert store.portfolio_order(original.client_order_id)['filled_notional'] == original.quantity * D(10)
    assert len(calls) == (3 if bundled else 2)
    assert len(broker.posts) == 1


@pytest.fixture
def setup(tmp_path):
    broker = Broker()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite')
    executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
    yield broker, store, executor
    store.close()


def create(executor, weights=None, symbols=SYMBOLS, initial=None, **kwargs):
    return executor.create(account_id='paper', strategy_id='test', strategy_version='1',
        trading_session='2026-11-24', weights=weights or {'AAPL': D('.5'), 'QQQ': D('.5')},
        owned_symbols=symbols, now=NOW, initial_inventory=initial, **kwargs)


def run(executor, identity, prices=None, rules=None, **kwargs):
    prices = {s: D(10) for s in SYMBOLS} if prices is None else prices
    quotes = {s: ExecutionQuote(s, p, p, NOW, NOW, '2026-11-24', 'test') for s, p in prices.items()}
    return executor.run_once(identity, equity=D(100), quotes=quotes,
        rules=rules or {s: InstrumentRules(D('.001'), D(1)) for s in SYMBOLS}, now=NOW, **kwargs)


@pytest.mark.parametrize('writer_backed', [False, True])
@pytest.mark.parametrize('attempted,status', [(False, S.NEW), (True, S.SUBMITTED), (True, S.CANCELED)])
@pytest.mark.parametrize('outcome', ['not_attempted', 'absent', 'timeout', 'connection', 'filled'])
def test_original_order_recovery_outcomes_preserve_reservations(setup, writer_backed, attempted, status, outcome):
    from factorlab.trading.portfolio_order_events import reduce_order_observation

    broker, store, executor = setup
    intent = OrderIntent(Market.BINANCE_EQUITY, 'AAPL', Side.BUY, OrderType.LIMIT,
                         D(1), D(10), 'original')
    identity = executor.create(account_id='paper', strategy_id='test', strategy_version='1',
        trading_session='day', weights={}, owned_symbols=['AAPL'], now=NOW,
        direct_orders=[(intent, D(10))])
    order = store.portfolio_order('original', plan_id=identity)
    order['attempted'], order['uncertain'] = attempted, True
    order['record'] = replace(order['record'], confirmed_status=status,
                              snapshot=replace(order['record'].snapshot, status=status))
    with store.transaction():
        store.save_order(order)
    queries, admissions = [], []

    def query(client_id):
        queries.append(client_id)
        failure = dict(not_attempted=SubmissionNotAttempted, absent=OrderAbsent,
                       timeout=TimeoutError, connection=ConnectionError).get(outcome)
        if failure is not None:
            raise failure(client_id)
        return OrderEvent(client_id, 'venue-original', S.FILLED, D(1), D(10),
                          NOW, 'official recovery', 'original-fill')

    class Writer:
        def resume(self):
            pass

        def submit(self, event, *, committed_at):
            admissions.append(event)
            with store.transaction():
                reduce_order_observation(store.db, event)

    def recover():
        if writer_backed:
            executor.reconcile_order(identity, 'original', event_writer=Writer(), query_order=query)
        else:
            with store.transaction():
                plan = store.plan(identity)
                executor._recover(plan, query)
                store.save_plan(plan)

    recover()
    saved = store.portfolio_order('original')
    assert saved['attempted'] is (False if outcome == 'not_attempted' else True if outcome == 'filled' else attempted)
    assert saved['uncertain'] is (attempted if outcome == 'absent' else outcome in {'timeout', 'connection'})
    reasons = store.plan(identity)['reasons']
    assert (reasons.get('AAPL') == 'ORDER_ABSENCE_AFTER_SUBMIT') is (attempted and outcome == 'absent')
    assert store.holdings('paper', 'test')['AAPL'] == (D(1) if outcome == 'filled' else D(0))
    assert saved['reservation_price'] == D(10)
    assert queries == ['original']
    recover()
    assert len(queries) == (1 if outcome == 'filled' else 2)
    assert len(admissions) <= 1
    assert broker.posts == []
    assert store.db.execute('SELECT count(*) FROM portfolio_confirmations').fetchone()[0] == (outcome == 'filled')


def test_corporate_split_is_atomic_replayable_and_idempotent_after_store_reopen(setup, tmp_path):
    broker, store, executor = setup
    identity = create(executor, {'AAPL': D('.5')}, symbols=('AAPL',))
    assert run(executor, identity).phase == 'INCREASE'
    assert run(executor, identity).phase == 'COMPLETE'
    original = broker.positions['AAPL']
    broker.positions['AAPL'] *= 2
    args = dict(account_id='paper', strategy_id='test', event_id='official-split',
                symbol='AAPL', quantity_ratio=D(2), basis_ratio=D(1), cash_flow=D(0),
                evidence={'announcement': 'official-id', 'activity': 'SSP-id'})
    executor.record_corporate_action(**args)
    assert D(store.db.execute('SELECT quantity FROM portfolio_claims').fetchone()[0]) == original * 2
    posts = len(broker.posts)
    reopened = PortfolioStore(tmp_path / 'portfolio.sqlite')
    resumed = PortfolioExecutor(broker, reopened, clock=lambda: NOW)
    resumed.record_corporate_action(**args)
    report = resumed.report(identity, official_equity=D(100))
    assert report.positions[0].owned_quantity == original * 2
    assert report.positions[0].owned_cost_basis == sum(
        order.quantity * order.limit_price for order in broker.posts)
    assert len(broker.posts) == posts
    with pytest.raises(ValueError, match='identity changed'):
        resumed.record_corporate_action(**dict(args, quantity_ratio=D(3)))
    reopened.close()


def test_split_blocks_unsubmitted_pre_action_intent_after_restart(setup, tmp_path):
    broker, store, executor = setup
    broker.positions['AAPL'] = D(5)
    identity = create(executor, {'AAPL': D('.7')}, symbols=('AAPL',),
                      initial={'AAPL': (D(5), D(10))}, quantity_deltas={'AAPL': D(2)})
    broker.positions['AAPL'] = D(10)
    executor.record_corporate_action(account_id='paper', strategy_id='test',
        event_id='split-before-first-post', symbol='AAPL', quantity_ratio=D(2),
        basis_ratio=D(1), cash_flow=D(0), evidence={'activity': 'official-SSP'},
        effective_at=NOW + timedelta(hours=1))
    reopened = PortfolioStore(tmp_path / 'portfolio.sqlite')
    resumed = PortfolioExecutor(broker, reopened, clock=lambda: NOW)
    result = run(resumed, identity)
    assert result.phase == 'WAITING'
    assert result.reasons['corporate_action'] == 'FROZEN_INTENT_REQUIRES_ACTION_RECONCILIATION'
    assert reopened.plan(identity)['request']['quantity_deltas'] == {'AAPL': D(2)}
    assert broker.posts == []
    reopened.close()


@pytest.mark.parametrize('timed', [True, False])
def test_spinoff_retains_child_inventory_and_allocates_official_cost_basis(setup, timed):
    broker, store, executor = setup
    identity = create(executor, {'AAPL': D('.5')}, symbols=('AAPL',))
    run(executor, identity)
    run(executor, identity)
    broker.positions['CHILD'] = D(1)
    action = dict(id='official-spin', symbol='AAPL', quantity_ratio=D(1),
                  basis_ratio=D('.8'), cash_flow=D(0),
                  effective_at=NOW + timedelta(hours=1),
                  allocations=[dict(symbol='CHILD', quantity=D(1), basis_fraction=D('.2'))],
                  evidence={'activity': 'official-SSO', 'cost_allocation': 'official-statement'})
    if not timed:
        action.pop('effective_at')
    args = dict(account_id='paper', strategy_id='test', actions=[action])
    executor.record_corporate_actions(**args)
    executor.record_corporate_actions(**args)
    report = executor.report(identity, official_equity=D(110))
    rows = {row.instrument_id: row for row in report.positions}
    assert rows['AAPL'].owned_quantity == D(5)
    assert rows['AAPL'].owned_cost_basis == D(40)
    assert rows['CHILD'].owned_quantity == D(1)
    assert rows['CHILD'].owned_cost_basis == D(10)
    assert store.plan(identity)['request']['owned'] == ['AAPL']
    dividend = dict(id='post-spin-dividend', symbol='AAPL', quantity_ratio=D(1),
                    basis_ratio=D(1), cash_flow=D('.5'),
                    effective_at=NOW + timedelta(hours=2), evidence={'activity': 'official-DIV'})
    if not timed:
        dividend.pop('effective_at')
    executor.record_corporate_actions(account_id='paper', strategy_id='test', actions=[dividend])
    broker.positions['CHILD'] = D(2)
    child_split = dict(id='child-split', symbol='CHILD', quantity_ratio=D(2),
                       basis_ratio=D(1), cash_flow=D(0),
                       effective_at=NOW + timedelta(hours=3), evidence={'activity': 'official-SSP-child'})
    if not timed:
        child_split.pop('effective_at')
    executor.record_corporate_actions(account_id='paper', strategy_id='test', actions=[child_split])
    report = executor.report(identity, official_equity=D(110))
    rows = {row.instrument_id: row for row in report.positions}
    assert rows['CHILD'].owned_quantity == D(2)
    assert rows['CHILD'].owned_cost_basis == D(10)
    assert rows['AAPL'].owned_cost_basis == D(40)
    assert report.corporate_cash_flow == D('.5')
    assert len(broker.posts) == 1


@pytest.mark.parametrize('timed_first', [True, False])
def test_unrelated_timed_and_anchored_actions_remain_reportable(setup, timed_first):
    broker, store, executor = setup
    identity = create(executor, symbols=('AAPL', 'QQQ'))
    run(executor, identity)
    run(executor, identity)
    anchored = dict(id='anchored-aapl', symbol='AAPL', quantity_ratio=D(2),
                    basis_ratio=D(1), cash_flow=D(0), evidence={'receipt': 'split'})
    timed = dict(id='timed-qqq', symbol='QQQ', quantity_ratio=D(1),
                 basis_ratio=D(1), cash_flow=D('.5'), effective_at=NOW + timedelta(hours=1),
                 evidence={'receipt': 'dividend'})
    for action in ([timed, anchored] if timed_first else [anchored, timed]):
        if action is anchored:
            broker.positions['AAPL'] *= 2
        executor.record_corporate_actions(account_id='paper', strategy_id='test', actions=[action])
    report = executor.report(identity, official_equity=D(150))
    rows = {row.instrument_id: row for row in report.positions}
    assert rows['AAPL'].owned_quantity == D(10)
    assert rows['QQQ'].owned_quantity == D(5)
    assert rows['AAPL'].owned_cost_basis == rows['QQQ'].owned_cost_basis == D(50)
    assert report.corporate_cash_flow == D('.5')


def test_connected_mixed_chronology_refuses_before_committing(setup):
    broker, store, executor = setup
    identity = create(executor, {'AAPL': D('.5')}, symbols=('AAPL',))
    run(executor, identity)
    run(executor, identity)
    executor.record_corporate_action(account_id='paper', strategy_id='test',
        event_id='timed-dividend', symbol='AAPL', quantity_ratio=D(1), basis_ratio=D(1),
        cash_flow=D('.5'), effective_at=NOW + timedelta(hours=1), evidence={'receipt': 'dividend'})
    broker.positions['AAPL'] *= 2
    with pytest.raises(ValueError, match='cannot mix'):
        executor.record_corporate_action(account_id='paper', strategy_id='test',
            event_id='ambiguous-split', symbol='AAPL', quantity_ratio=D(2), basis_ratio=D(1),
            cash_flow=D(0), evidence={'receipt': 'split'})
    assert store.db.execute('SELECT COUNT(*) FROM portfolio_corporate_actions').fetchone()[0] == 1
    assert D(store.db.execute('SELECT quantity FROM portfolio_claims').fetchone()[0]) == D(5)


def test_late_split_replays_before_post_effective_fill(setup):
    broker, store, executor = setup
    first = create(executor, {'AAPL': D('.5')}, symbols=('AAPL',))
    run(executor, first)
    run(executor, first)
    confirm = broker.confirm

    def later_confirmation(*args):
        event = replace(confirm(*args), event_time=NOW + timedelta(days=2))
        broker.events[event.client_order_id] = event
        return event

    broker.confirm = later_confirmation
    second = create(executor, {'AAPL': D('.7')}, symbols=('AAPL',),
                    rebalance_id='post-effective-buy', quantity_deltas={'AAPL': D(2)})
    run(executor, second)
    run(executor, second)
    broker.positions['AAPL'] += D(5)
    args = dict(account_id='paper', strategy_id='test', event_id='late-official-split',
                symbol='AAPL', quantity_ratio=D(2), basis_ratio=D(1), cash_flow=D(0),
                evidence={'activity': 'official-SSP'}, effective_at=NOW + timedelta(days=1))
    executor.record_corporate_action(**args)
    executor.record_corporate_action(**args)
    report = executor.report(second, official_equity=D(150))
    assert report.positions[0].owned_quantity == D(12)
    assert report.positions[0].owned_cost_basis == D(70)
    assert len(broker.posts) == 2


def test_same_day_corporate_actions_reconcile_final_quantity_atomically(setup):
    broker, store, executor = setup
    identity = create(executor, {'AAPL': D('.5')}, symbols=('AAPL',))
    run(executor, identity)
    run(executor, identity)
    original = broker.positions['AAPL']
    actions = [dict(id=f'split-{i}', symbol='AAPL', quantity_ratio=D(2),
                    basis_ratio=D(1), cash_flow=D(0), evidence={'activity': f'SSP-{i}'})
               for i in range(2)]
    args = dict(account_id='paper', strategy_id='test', actions=actions)
    broker.positions['AAPL'] = original * 3
    with pytest.raises(ValueError, match='official shares'):
        executor.record_corporate_actions(**args)
    assert store.db.execute('SELECT COUNT(*) FROM portfolio_corporate_actions').fetchone()[0] == 0
    broker.positions['AAPL'] = original * 4
    executor.record_corporate_actions(**args)
    executor.record_corporate_actions(**args)
    assert store.db.execute('SELECT COUNT(*) FROM portfolio_corporate_actions').fetchone()[0] == 2
    report = executor.report(identity, official_equity=D(100))
    assert report.positions[0].owned_quantity == original * 4
    assert report.positions[0].owned_cost_basis == D(50)
    assert len(broker.posts) == 1


def test_corporate_split_does_not_block_on_unrelated_pending_order(setup):
    broker, store, executor = setup
    submit = broker.submit_order

    def submit_with_pending_qqq(intent):
        broker.mode = 'pending' if intent.instrument_id == 'QQQ' else 'fill'
        return submit(intent)

    broker.submit_order = submit_with_pending_qqq
    identity = create(executor)
    run(executor, identity)
    original = broker.positions['AAPL']
    broker.positions['AAPL'] *= 2
    executor.record_corporate_action(account_id='paper', strategy_id='test',
        event_id='aapl-split-with-qqq-pending', symbol='AAPL', quantity_ratio=D(2),
        basis_ratio=D(1), cash_flow=D(0), evidence={'activity': 'official-SSP'})
    claim = store.db.execute("SELECT quantity FROM portfolio_claims WHERE symbol='AAPL'").fetchone()
    assert D(claim[0]) == original * 2
    assert store.orders(identity)[1]['record'].snapshot.status == S.SUBMITTED


def test_corporate_split_mismatched_official_inventory_rolls_back(setup):
    broker, store, executor = setup
    identity = create(executor, {'AAPL': D('.5')}, symbols=('AAPL',))
    assert run(executor, identity).phase == 'INCREASE'
    assert run(executor, identity).phase == 'COMPLETE'
    original = broker.positions['AAPL']
    with pytest.raises(ValueError, match='official shares'):
        executor.record_corporate_action(account_id='paper', strategy_id='test',
            event_id='unposted-split', symbol='AAPL', quantity_ratio=D(2),
            basis_ratio=D(1), cash_flow=D(0), evidence={'announcement': 'official-id'})
    assert D(store.db.execute('SELECT quantity FROM portfolio_claims').fetchone()[0]) == original
    assert store.db.execute('SELECT COUNT(*) FROM portfolio_corporate_actions').fetchone()[0] == 0


def test_flat_ownership_handover_preserves_historical_tasks(setup):
    broker, store, executor = setup
    identity = create(executor, {'AAPL': D(0)}, symbols=('AAPL',))
    assert run(executor, identity).phase == 'COMPLETE'
    executor.transfer_flat_ownership(account_id='paper', from_strategy='test',
                                    to_strategy='V69_CAUSAL', symbols=('AAPL',), request_id='handover')
    assert store.plan(identity)['phase'] == 'COMPLETE'
    assert store.db.execute('SELECT strategy FROM portfolio_claims').fetchone()[0] == 'V69_CAUSAL'
    assert broker.posts == []
    executor.create(account_id='paper', strategy_id='V69_CAUSAL', strategy_version='69.2',
        trading_session='2026-11-30', weights={'AAPL': D(0)}, owned_symbols=('AAPL',), now=NOW)


def test_flat_handover_rejects_unfinished_predecessor(setup):
    _, store, executor = setup
    create(executor, {'AAPL': D(0)}, symbols=('AAPL',))
    with pytest.raises(ValueError, match='completed predecessor'):
        executor.transfer_flat_ownership(account_id='paper', from_strategy='test',
                                        to_strategy='V69_CAUSAL', symbols=('AAPL',), request_id='handover')
    assert store.db.execute('SELECT strategy FROM portfolio_claims').fetchone()[0] == 'test'


def test_flat_handover_rejects_unclaimed_official_inventory(setup):
    broker, store, executor = setup
    identity = create(executor, {'AAPL': D(0)}, symbols=('AAPL',))
    run(executor, identity)
    broker.positions['AAPL'] = D(1)
    with pytest.raises(ValueError, match='flat official inventory'):
        executor.transfer_flat_ownership(account_id='paper', from_strategy='test',
                                        to_strategy='V69_CAUSAL', symbols=('AAPL',), request_id='handover')
    assert store.db.execute('SELECT strategy FROM portfolio_claims').fetchone()[0] == 'test'




def test_marketable_limit_uses_bounded_price_and_preserves_native_quantity(setup):
    broker, store, executor = setup
    identity = create(executor, {'AAPL': D(1)}, symbols={'AAPL'},
                      quantity_deltas={'AAPL': D(2)})
    rule = InstrumentRules(D('.001'), D(1), price_tick=D('.01'),
                           limit_price_tolerance=D('.001'))
    run(executor, identity, rules={'AAPL': rule})
    assert broker.posts[0].quantity == D(2)
    assert broker.posts[0].limit_price == D('10.01')
    assert store.orders(identity)[0]['reference_price'] == D(10)
    assert broker.cash == D('79.98')


@pytest.mark.parametrize('restart', [False, True])
def test_complete_qqq_plan_cannot_trade_after_aapl_rotation(tmp_path, restart):
    path = tmp_path / 'terminal.sqlite'
    broker = Broker()
    store = PortfolioStore(path)
    executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
    original = create(executor, {'QQQ': D(1)}, symbols={'QQQ', 'AAPL'})
    run(executor, original)
    assert run(executor, original).phase == 'COMPLETE'
    rotation = create(executor, {'AAPL': D(1)}, symbols={'QQQ', 'AAPL'}, rebalance_id='rotate')
    run(executor, rotation)
    run(executor, rotation)
    assert run(executor, rotation).phase == 'COMPLETE'
    assert broker.positions == {'QQQ': D(0), 'AAPL': D(10)}
    before_posts = tuple(broker.posts)
    before_ids = tuple(o['record'].snapshot.intent.client_order_id for o in store.orders(original))
    if restart:
        store.close()
        store = PortfolioStore(path)
        executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
    assert run(executor, original).phase == 'COMPLETE'
    assert tuple(broker.posts) == before_posts
    assert tuple(o['record'].snapshot.intent.client_order_id for o in store.orders(original)) == before_ids
    assert broker.positions == {'QQQ': D(0), 'AAPL': D(10)}
    store.close()


def test_abandoned_empty_plan_does_not_trade_successor_inventory(setup):
    broker, store, executor = setup
    original = create(executor, {'QQQ': D(1)}, symbols={'QQQ', 'AAPL'})
    executor.abandon(original)
    successor = create(executor, {'AAPL': D(1)}, symbols={'QQQ', 'AAPL'}, rebalance_id='successor')
    run(executor, successor)
    run(executor, successor)
    posts = tuple(broker.posts)
    assert run(executor, original).phase == 'COMPLETE'
    assert tuple(broker.posts) == posts
    assert not store.orders(original)
    assert broker.positions['AAPL'] == 10
    assert store.plan(original)['reasons']['plan'] == 'ABANDONED_REBALANCE'


def test_complete_replay_accounts_late_fill_without_new_children(setup):
    broker, store, executor = setup
    broker.mode = 'partial'
    original = create(executor, {'QQQ': D('.5')}, symbols={'QQQ', 'AAPL'})
    run(executor, original)
    order = broker.posts[0]
    executor.cancel(original, order.client_order_id)
    assert run(executor, original).phase == 'COMPLETE'
    broker.confirm(order.client_order_id, order.quantity, S.FILLED)
    posts = tuple(broker.posts)
    assert run(executor, original).phase == 'COMPLETE'
    assert tuple(broker.posts) == posts
    assert len(store.orders(original)) == 1
    assert store.orders(original)[0]['record'].snapshot.cumulative_filled_quantity == order.quantity
    quantity = store.db.execute('SELECT quantity FROM portfolio_claims WHERE symbol=?', ('QQQ',)).fetchone()[0]
    assert D(quantity) == order.quantity


def test_eight_symbols_share_one_cash_and_nav(setup):
    broker, store, executor = setup
    identity = create(executor, {s: D('.125') for s in SYMBOLS})
    run(executor, identity)
    result = run(executor, identity)
    assert result.phase == 'COMPLETE'
    assert len(broker.posts) == 8
    assert broker.cash == 0
    assert set(broker.positions.values()) == {D('1.25')}
    assert sum(i.quantity * i.limit_price for i in broker.posts) == 100
    assert store.plan(identity)['request']['weights'] == {s: D('.125') for s in SYMBOLS}


def test_sell_then_realized_cash_funds_buys(setup):
    broker, store, executor = setup
    broker.cash, broker.positions = D(0), {'AAPL': D(10)}
    identity = create(executor, initial={'AAPL': (D(10), D(10))})
    run(executor, identity)
    assert [(i.instrument_id, i.side, i.quantity) for i in broker.posts] == [('AAPL', Side.SELL, D(5))]
    assert broker.cash == 50
    run(executor, identity)
    assert broker.posts[-1].side == Side.BUY and broker.posts[-1].instrument_id == 'QQQ'
    assert broker.cash == 0
    assert run(executor, identity).phase == 'COMPLETE'


def test_partial_sells_and_restart_never_spend_anticipated_cash(setup):
    broker, store, executor = setup
    broker.cash, broker.positions, broker.mode = D(0), {'AAPL': D(10)}, 'partial'
    identity = create(executor, initial={'AAPL': (D(10), D(10))})
    run(executor, identity)
    restored = PortfolioExecutor(broker, store, clock=lambda: NOW)
    assert run(restored, identity).phase == 'WAITING'
    assert len(broker.posts) == 1
    order = broker.posts[0]
    broker.confirm(order.client_order_id, order.quantity, S.FILLED)
    broker.mode = 'fill'
    run(restored, identity)
    assert len(broker.posts) == 2 and broker.cash == 0
    assert broker.positions == {'AAPL': D(5), 'QQQ': D(5)}


def test_lost_post_response_queries_identity_without_duplicate(setup):
    broker, store, executor = setup
    broker.mode = 'timeout'
    identity = create(executor)
    run(executor, identity)
    assert len(broker.posts) == 1
    # Unknown execution retains its cash reservation until identity recovery.
    run(PortfolioExecutor(broker, store, clock=lambda: NOW), identity)
    assert run(executor, identity).phase == 'COMPLETE'
    assert len(broker.posts) == 2
    assert set(broker.queries) == {i.client_order_id for i in broker.posts}


def test_actual_process_crash_preserves_submission_marker_and_recovers(tmp_path):
    path = tmp_path / 'restart.sqlite'
    broker = Broker()
    store = PortfolioStore(path)
    executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
    identity = create(executor)
    broker.crash_after_post = True
    with pytest.raises(SystemExit):
        run(executor, identity)
    store.close()
    broker.crash_after_post = False
    recovered = PortfolioStore(path)
    restored = PortfolioExecutor(broker, recovered, clock=lambda: NOW)
    run(restored, identity)
    assert len(broker.posts) == 2
    assert broker.cash == 0
    assert run(restored, identity).phase == 'COMPLETE'
    recovered.close()


def test_eventually_consistent_404_never_reposts_attempted_order(setup):
    broker, store, executor = setup
    broker.mode = 'timeout'
    identity = create(executor)
    run(executor, identity)
    broker.absent_after_post = True
    result = run(PortfolioExecutor(broker, store, clock=lambda: NOW), identity)
    assert result.phase == 'WAITING'
    assert len(broker.posts) == 1
    assert 'ORDER_ABSENCE_AFTER_SUBMIT' in result.reasons.values()
    assert set(result.reasons.values()) <= {'ORDER_ABSENCE_AFTER_SUBMIT', 'UNRESOLVED_ORDER_OUTCOME'}


def test_restart_before_any_post_and_duplicate_week(setup):
    broker, store, executor = setup
    identity = create(executor)
    assert create(executor) == identity
    run(PortfolioExecutor(broker, store, clock=lambda: NOW), identity)
    run(executor, identity)
    assert len(broker.posts) == 2
    with pytest.raises(ValueError, match='different targets'):
        create(executor, {'AAPL': D('.25')})


def test_weight_only_journal_replays_after_quantity_interface_upgrade(setup):
    from factorlab.trading.storage import dumps

    broker, store, executor = setup
    identity = create(executor)
    old = store.plan(identity)
    del old['request']['quantity_deltas']
    del old['request']['signal_inputs']
    with store.transaction():
        store.db.execute('UPDATE portfolio_plans SET payload=? WHERE id=?', (dumps(old), identity))
    assert create(executor) == identity
    run(executor, identity)
    assert len(broker.posts) == 2


def test_unknown_outcome_blocks_next_child_and_other_strategy(setup):
    broker, store, executor = setup
    broker.mode = 'timeout'
    first = create(executor, {'AAPL': D('.2'), 'QQQ': D('.2')}, symbols={'AAPL', 'QQQ'})
    run(executor, first)
    assert len(broker.posts) == 1
    broker.absent_after_post = True
    other = executor.create(account_id='paper', strategy_id='other', strategy_version='1',
        trading_session='2026-11-24', weights={'GE': D('.2')}, owned_symbols={'GE'}, now=NOW)
    result = run(executor, other)
    assert result.reasons['account'] == 'UNRESOLVED_ORDER_OUTCOME'
    assert len(broker.posts) == 1


def test_missing_sell_quote_blocks_funded_buy(setup):
    broker, store, executor = setup
    broker.positions = {'AAPL': D(1)}
    identity = create(executor, initial={'AAPL': (D(1), D(10))},
        quantity_deltas={'AAPL': D(-1), 'QQQ': D(1)})
    result = run(executor, identity, prices={'QQQ': D(10)})
    assert result.phase == 'BLOCKED'
    assert result.reasons['AAPL'] == 'MISSING_QUOTE'
    assert not broker.posts
    run(executor, identity)
    assert [i.side for i in broker.posts] == [Side.SELL]
    run(executor, identity)
    assert [i.side for i in broker.posts] == [Side.SELL, Side.BUY]


def test_abandon_empty_blocked_plan_permits_owned_cleanup(setup):
    broker, store, executor = setup
    identity = create(executor, symbols=(s for s in SYMBOLS))
    assert run(executor, identity, prices={}).phase == 'BLOCKED'
    executor.abandon(identity)
    assert run(executor, identity).phase == 'COMPLETE'
    assert not broker.posts
    successor = create(executor, {'AAPL': D(0)}, rebalance_id='cleanup')
    assert run(executor, successor).phase == 'COMPLETE'


def test_unsubmitted_outbox_can_be_abandoned_without_post(setup):
    from factorlab.trading.portfolio_execution import SubmissionNotAttempted
    broker, store, executor = setup
    executor.clock = lambda: NOW + timedelta(seconds=6)
    identity = create(executor)
    run(executor, identity)
    def absent(client_id):
        raise SubmissionNotAttempted(client_id)
    broker.query_order = absent
    executor.abandon(identity)
    assert store.plan(identity)['phase'] == 'COMPLETE'
    assert all(o['record'].snapshot.status == S.CANCELED for o in store.orders(identity))
    assert not broker.posts


def test_recovered_outbox_rechecks_tradability(setup):
    broker, store, executor = setup
    identity = create(executor)
    executor.clock = lambda: NOW + timedelta(seconds=6)
    run(executor, identity)
    executor.clock = lambda: NOW
    result = run(executor, identity, rules={s: InstrumentRules(D('.001'), D(1), tradable=False)
                                           for s in SYMBOLS})
    assert not broker.posts
    assert set(result.reasons.values()) == {'NOT_TRADABLE'}


def test_predecessor_late_fill_cannot_reverse_native_buy_direction(setup):
    broker, store, executor = setup
    broker.mode = 'partial'
    first = create(executor, {'AAPL': D('.5')}, symbols={'AAPL'})
    run(executor, first)
    old = broker.posts[0]
    executor.cancel(first, old.client_order_id)
    run(executor, first)
    successor = create(executor, {'AAPL': D('.5')}, symbols={'AAPL'},
        rebalance_id='successor', quantity_deltas={'AAPL': D(1)})
    broker.confirm(old.client_order_id, old.quantity, S.FILLED)
    broker.mode = 'fill'
    run(executor, successor)
    assert broker.posts[-1].side == Side.BUY
    assert broker.posts[-1].quantity == D(1)
    assert broker.positions['AAPL'] == D(6)


def test_cash_shortfall_does_not_normalize_targets(setup):
    broker, store, executor = setup
    broker.cash = D(60)
    identity = create(executor)
    run(executor, identity)
    result = run(executor, identity)
    assert result.targets == {'AAPL': D(5), 'QQQ': D(5), **{s: D(0) for s in SYMBOLS if s not in {'AAPL', 'QQQ'}}}
    assert broker.positions == {'AAPL': D(5), 'QQQ': D(1)}
    assert broker.cash == 0
    assert 'QQQ' in result.reasons


def test_missing_quote_preserves_allocation_and_other_symbol_executes(setup):
    broker, store, executor = setup
    identity = create(executor)
    result = run(executor, identity, prices={'QQQ': D(10)})
    assert result.reasons['AAPL'] == 'MISSING_QUOTE'
    assert [i.instrument_id for i in broker.posts] == ['QQQ']
    assert broker.cash == 50
    run(executor, identity)
    assert len(broker.posts) == 2


def test_unowned_inventory_not_implicitly_adopted_or_sold(setup):
    broker, store, executor = setup
    broker.positions = {'AAPL': D(7), 'GE': D(3)}
    identity = create(executor)
    result = run(executor, identity)
    assert result.reasons['AAPL'] == 'POSITION_OWNERSHIP_MISMATCH'
    assert result.reasons['GE'] == 'POSITION_OWNERSHIP_MISMATCH'
    assert [i.instrument_id for i in broker.posts] == ['QQQ']
    assert broker.positions['AAPL'] == 7 and broker.positions['GE'] == 3


def test_different_strategy_cannot_claim_same_symbol(setup):
    broker, store, executor = setup
    create(executor)
    with pytest.raises(ValueError, match='ownership conflict'):
        executor.create(account_id='paper', strategy_id='other', strategy_version='1',
            trading_session='2026-11-24', weights={'AAPL': D('.1')}, owned_symbols={'AAPL'}, now=NOW)


def test_rejection_records_residual_without_reallocation(setup):
    broker, store, executor = setup
    broker.mode = 'reject'
    identity = create(executor)
    run(executor, identity)
    result = run(executor, identity)
    assert set(result.reasons.values()) == {'ORDER_REJECTED_RESIDUAL'}
    assert len(broker.posts) == 2 and broker.cash == 100

    from factorlab.research.execution_rejections import plan_rejections, summarize_rejections
    evidence = plan_rejections(store, identity)
    assert len(evidence) == 2
    assert {row['source'] for row in evidence} == {'test broker'}
    assert {row['current_status'] for row in evidence} == {'REJECTED'}
    assert {row['symbol'] for row in evidence} == {'AAPL', 'QQQ'}
    summary = summarize_rejections(evidence + evidence,
                                  {row['child_id']: D(10) for row in evidence})
    assert summary['test broker']['child_count'] == 2
    assert summary['test broker']['unfilled_mid_notional'] == sum(
        (intent.quantity * D(10) for intent in broker.posts), D(0))
    assert len(store.confirmations(identity)) == 2
    from factorlab.research.execution_rejections import recover_rejections
    database = store.db.execute('PRAGMA database_list').fetchone()[2]
    assert recover_rejections(database, 'paper') == evidence
    assert recover_rejections(database, 'other-account') == ()
    other = create(executor, {'BA': D('.1')}, rebalance_id='another-signal')
    assert store.confirmations(other) == ()


def test_partial_cancellation_is_not_rejection_after_restart(setup):
    from factorlab.research.execution_rejections import plan_rejections, rejection_receipt

    broker, store, executor = setup
    broker.mode = 'partial'
    identity = create(executor, {'AAPL': D('.5')})
    run(executor, identity)
    intent = broker.posts[0]
    broker.confirm(intent.client_order_id, intent.quantity / 2, S.CANCELED)
    run(executor, identity)
    run(executor, identity)
    evidence = plan_rejections(store, identity)
    assert evidence == ()
    database = store.db.execute('PRAGMA database_list').fetchone()[2]
    reopened = PortfolioStore(database)
    try:
        assert plan_rejections(reopened, identity) == evidence
        receipt = rejection_receipt(reopened, identity, {'AAPL': 'ORDER_REJECTED_RESIDUAL'})
        assert receipt['rejection_sources'] == {}
        assert receipt['residual_reasons'] == {'AAPL': 'ORDER_REJECTED_RESIDUAL'}
        assert receipt['rejection_events'] == evidence
    finally:
        reopened.close()


def test_stale_and_cross_symbol_quotes(setup):
    broker, store, executor = setup
    identity = create(executor)
    stale = ExecutionQuote('AAPL', D(10), D(10), NOW - timedelta(seconds=6), NOW,
                           '2026-11-24', 'test')
    result = executor.run_once(identity, equity=D(100), quotes={'AAPL': stale},
        rules={'AAPL': InstrumentRules(D('.001'), D(1))}, now=NOW)
    assert result.reasons['AAPL'] == 'STALE_QUOTE'
    with pytest.raises(ValueError, match='cross-instrument'):
        executor.run_once(identity, equity=D(100), quotes={'AAPL': replace(stale, instrument_id='QQQ')},
            rules={}, now=NOW)
    assert not broker.posts


def test_minimum_notional_and_fractional_step(setup):
    broker, store, executor = setup
    identity = create(executor, {'AAPL': D('.003'), 'QQQ': D('.33333')})
    result = run(executor, identity)
    assert result.reasons['AAPL'] == 'BELOW_MINIMUM_NOTIONAL'
    assert broker.posts[0].quantity == D('3.333')
    assert broker.cash == D('66.670')


def test_constraints_and_signal_time_dependency(setup):
    broker, store, executor = setup
    with pytest.raises(ValueError):
        create(executor, {'TQQQ': D('1.1')})
    identity = create(executor, {'TQQQ': D('.8')}, economic_multipliers={'TQQQ': D(3)})
    result = run(executor, identity, not_before=NOW)
    assert result.reasons['TQQQ'] == 'QUOTE_PRECEDES_DECISION_INPUT'
    assert not broker.posts
    run(executor, identity)
    assert broker.posts[0].quantity == 8
    assert store.plan(identity)['request']['weights']['TQQQ'] == D('.8')


def test_external_order_is_not_canceled_or_traded_over(setup):
    broker, store, executor = setup
    identity = create(executor)
    from factorlab.trading.contracts import OrderIntent, OrderType
    foreign = OrderIntent(Market.BINANCE_EQUITY, 'AAPL', Side.BUY, OrderType.LIMIT,
        D(8), D(10), 'foreign')
    broker.foreign = (OrderSnapshot(foreign, S.SUBMITTED),)
    result = run(executor, identity)
    assert result.reasons['AAPL'] == 'FOREIGN_ORDER_CONFLICT'
    assert [(i.instrument_id, i.quantity) for i in broker.posts] == [('QQQ', D(2))]
    assert broker.foreign[0].intent.client_order_id == 'foreign'


def test_local_pending_outbox_reserves_cash_from_other_strategy(setup):
    broker, store, executor = setup
    identity = create(executor, {'AAPL': D(1)}, symbols={'AAPL'})
    broker.mode = 'pending'
    run(executor, identity)
    other = executor.create(account_id='paper', strategy_id='other', strategy_version='1',
        trading_session='2026-11-24', weights={'QQQ': D(1)}, owned_symbols={'QQQ'}, now=NOW)
    result = run(executor, other)
    assert result.reasons['QQQ'] == 'INSUFFICIENT_CASH'
    assert len(broker.posts) == 1


@pytest.mark.parametrize('batch', [False, True])
def test_cancel_race_late_fill_recovered_by_successor_plan(setup, batch):
    broker, store, executor = setup
    batches = []
    if batch:
        def query_orders(client_ids):
            batches.append(tuple(client_ids))
            return broker.query_order
        broker.query_orders = query_orders
    broker.cash, broker.positions, broker.mode = D(0), {'AAPL': D(10)}, 'partial'
    identity = create(executor, {'AAPL': D('.5')}, initial={'AAPL': (D(10), D(10))})
    run(executor, identity)
    sell = broker.posts[0]
    executor.cancel(identity, sell.client_order_id)
    assert run(executor, identity).phase == 'COMPLETE'
    successor = executor.create(account_id='paper', strategy_id='test', strategy_version='1',
        trading_session='next-session', weights={'AAPL': D('.5'), 'QQQ': D('.5')},
        owned_symbols=SYMBOLS, now=NOW)
    broker.confirm(sell.client_order_id, sell.quantity, S.FILLED)
    broker.mode = 'fill'
    quotes = {s: ExecutionQuote(s, D(10), D(10), NOW, NOW, 'next-session', 'test') for s in SYMBOLS}
    executor.run_once(successor, equity=D(100), quotes=quotes,
        rules={s: InstrumentRules(D('.001'), D(1)) for s in SYMBOLS}, now=NOW)
    assert [(i.side, i.instrument_id) for i in broker.posts] == [(Side.SELL, 'AAPL'), (Side.BUY, 'QQQ')]
    assert broker.positions == {'AAPL': D(5), 'QQQ': D(5)}
    assert broker.cash == 0
    if batch:
        assert any(sell.client_order_id in ids for ids in batches)


def test_cash_commitment_appearing_before_post_is_readmitted(setup):
    broker, store, executor = setup
    from factorlab.trading.contracts import OrderIntent, OrderType
    foreign = OrderIntent(Market.BINANCE_EQUITY, 'QQQ', Side.BUY, OrderType.LIMIT,
                          D(8), D(10), 'late-foreign-order')
    original = broker.read_account
    reads = 0

    def changed_account():
        nonlocal reads
        reads += 1
        if reads == 3:
            broker.foreign = (OrderSnapshot(foreign, S.SUBMITTED),)
        return original()

    broker.read_account = changed_account
    identity = create(executor, {'AAPL': D(1)}, symbols={'AAPL'})
    result = run(executor, identity)
    assert not broker.posts
    assert result.reasons['AAPL'] == 'INSUFFICIENT_CASH'
    assert not store.orders(identity)[0]['attempted']


def test_quote_expiring_during_account_requests_is_not_submitted(setup):
    broker, store, executor = setup
    executor.clock = lambda: NOW + timedelta(seconds=6)
    identity = create(executor)
    result = run(executor, identity)
    assert not broker.posts
    assert set(result.reasons.values()) == {'STALE_QUOTE'}


def test_refresh_after_account_read_keeps_original_limit_and_quantity(setup):
    broker, store, executor = setup
    identity = create(executor, {'AAPL': D('.5')}, symbols={'AAPL'})
    later = NOW + timedelta(seconds=6)
    executor.clock = lambda: later
    refreshes = []

    def refresh():
        refreshes.append(later)
        return {'AAPL': ExecutionQuote('AAPL', D(11), D(11), later, later,
                                      '2026-11-24', 'test')}

    initial = {'AAPL': ExecutionQuote('AAPL', D(10), D(10), NOW, NOW, '2026-11-24', 'test')}
    executor.run_once(identity, equity=D(100), quotes=initial,
        rules={'AAPL': InstrumentRules(D('.001'), D(1))}, now=NOW,
        refresh_quotes=refresh)
    assert refreshes == [later]
    assert broker.posts[0].quantity == 5
    assert broker.posts[0].limit_price == 10
    assert store.orders(identity)[0]['reference_price'] == 10


@pytest.mark.parametrize('late_stale', [False, True])
def test_late_admission_refreshes_after_adapter_preparation(setup, late_stale):
    from factorlab.trading.portfolio_risk import PortfolioRiskLimits

    broker, store, executor = setup
    executor.capital_policy.configure(account_id='paper', currency='USD', budget=D(100), fee_rate=D(0))
    executor.allocate(account_id='paper', strategy_id='test', allocation_id='test-capital',
                      capital=D(100), initial_cash=D(100), official_equity=D(100))
    executor.capital_policy.bind(account_id='paper', strategy_id='test',
                                 instance_id='test', allocation_id='test-capital')
    executor.configure_portfolio_risk('paper', PortfolioRiskLimits())
    identity = create(executor, {'AAPL': D('.5')}, symbols={'AAPL'})
    current = NOW
    executor.clock = lambda: current
    refreshes = []

    def refresh():
        refreshes.append(current)
        observed = NOW if late_stale else current
        return {'AAPL': ExecutionQuote('AAPL', D(11), D(11), observed, observed,
                                      '2026-11-24', 'test')}

    def submit(intent, admit):
        nonlocal current
        current = NOW + timedelta(seconds=6)
        admit(broker.read_account())
        return broker.submit_order(intent)

    broker.submit_risk_checked = submit
    result = run(executor, identity, prices={'AAPL': D(10)}, refresh_quotes=refresh)
    assert refreshes == [NOW, NOW + timedelta(seconds=6)]
    order = store.orders(identity)[0]
    if late_stale:
        assert not broker.posts
        assert order['record'].snapshot.status == S.REJECTED
        assert result.reasons['AAPL'] == 'STALE_QUOTE'
    else:
        assert broker.posts == [order['record'].snapshot.intent]
        assert broker.posts[0].quantity == 5
        assert broker.posts[0].limit_price == 10
        assert order['reference_price'] == 10
        executor.run_once(identity, equity=D(100), quotes=refresh(),
            rules={'AAPL': InstrumentRules(D('.001'), D(1))}, now=current,
            refresh_quotes=refresh)
        assert len(broker.posts) == 1


def test_cancel_cannot_touch_foreign_order(setup):
    broker, store, executor = setup
    identity = create(executor)
    with pytest.raises(StopIteration):
        executor.cancel(identity, 'foreign')
    assert not broker.posts


def test_legal_price_tick_and_cash_budget_use_same_rounded_price(setup):
    broker, store, executor = setup
    identity = create(executor, {'AAPL': D(1)}, symbols={'AAPL'})
    run(executor, identity, prices={'AAPL': D('10.001')},
        rules={'AAPL': InstrumentRules(D('.001'), D(1), price_tick=D('.01'))})
    assert broker.posts[0].limit_price == D('10.01')
    assert broker.posts[0].quantity * D('10.01') <= 100
    assert store.orders(identity)[0]['reference_price'] == D('10.001')


def test_two_distinct_intraday_decisions_and_repeat_identity(setup):
    broker, store, executor = setup
    first = create(executor)
    run(executor, first)
    run(executor, first)
    second = create(executor, {'AAPL': D('.25'), 'QQQ': D('.75')}, rebalance_id='intraday-2')
    assert first != second
    assert create(executor, {'AAPL': D('.25'), 'QQQ': D('.75')}, rebalance_id='intraday-2') == second
    run(executor, second)
    run(executor, second)
    run(executor, second)
    assert broker.positions == {'AAPL': D('2.5'), 'QQQ': D('7.5')}
    assert len(broker.posts) == 4


def test_multiple_partial_buys_restart_and_account_restore(setup):
    broker, store, executor = setup
    broker.mode = 'partial'
    identity = create(executor)
    assert run(executor, identity).phase == 'WAITING'
    assert len(broker.posts) == 2
    restored = PortfolioExecutor(broker, store, clock=lambda: NOW)
    assert run(restored, identity).phase == 'WAITING'
    for order in broker.posts:
        broker.confirm(order.client_order_id, order.quantity, S.FILLED)
    assert run(restored, identity).phase == 'COMPLETE'
    assert len(broker.posts) == 2 and broker.cash == 0
    report = restored.report(identity, official_equity=D(100))
    assert report.official_cash == 0 and report.traded_notional == 100
    assert report.tracking_error == 0
    assert {row.instrument_id: row.owned_quantity for row in report.positions if row.owned_quantity} == {'AAPL': D(5), 'QQQ': D(5)}


def test_disconnect_requires_rest_identity_recovery(setup):
    broker, store, executor = setup
    broker.mode = 'pending'
    identity = create(executor)
    run(executor, identity)
    original = broker.query_order

    def disconnected(_):
        raise ConnectionError('trade stream and transport disconnected')

    broker.query_order = disconnected
    assert run(executor, identity).phase == 'WAITING'
    assert len(broker.posts) == 2
    broker.query_order = original
    for order in broker.posts:
        broker.confirm(order.client_order_id, order.quantity, S.FILLED)
    assert run(executor, identity).phase == 'COMPLETE'
    assert len(broker.posts) == 2


def test_uncertain_cancel_with_racing_full_fill_never_replaces_sell(setup):
    broker, store, executor = setup
    broker.cash, broker.positions, broker.mode = D(0), {'AAPL': D(10)}, 'partial'
    identity = create(executor, {'AAPL': D('.5')}, initial={'AAPL': (D(10), D(10))})
    run(executor, identity)
    order = broker.posts[0]

    def racing_cancel(client_id):
        broker.confirm(client_id, order.quantity, S.FILLED)
        raise TimeoutError('cancel response lost during fill')

    broker.cancel_order = racing_cancel
    executor.cancel(identity, order.client_order_id)
    assert run(executor, identity).phase == 'COMPLETE'
    assert broker.positions['AAPL'] == 5 and len(broker.posts) == 1


def test_explicit_strategy_quantities_are_not_resized_at_execution_prices(setup):
    broker, store, executor = setup
    identity = create(executor, {'AAPL': D('.5'), 'QQQ': D('.5')},
        quantity_deltas={'AAPL': D('1.23456')},
        signal_inputs={'session': '2026-11-23', 'adjust_ratio': D('.5')})
    run(executor, identity, prices={'AAPL': D(20), 'QQQ': D(10)})
    result = run(executor, identity)
    assert len(broker.posts) == 1
    assert broker.posts[0].quantity == D('1.234')
    assert result.targets['AAPL'] == D('1.23456')
    assert result.targets['QQQ'] == 0
    assert result.reasons['AAPL'] == 'ORDER_FILLED_RESIDUAL'
    assert store.plan(identity)['request']['signal_inputs']['adjust_ratio'] == D('.5')
    with pytest.raises(ValueError, match='different targets'):
        create(executor, quantity_deltas={'AAPL': D(2)})


def test_native_decision_checkpoint_and_capped_orders_are_one_immutable_plan(setup):
    from factorlab.integrations.alpaca.strategy_orders import create_strategy_plan

    broker, store, executor = setup
    decision = dict(weights={'AAPL': .04, 'QQQ': .04},
        orders=[dict(symbol='AAPL', side='buy', adjusted_quantity=2.5)],
        state={'last_week': [2026, 48]})
    args = dict(decision=decision, adjustment_ratios={'AAPL': D('.4'), 'QQQ': D(1)},
        signal_inputs={'previous_session': '2026-11-23', 'history_id': 'fixture'},
        account_id='paper', strategy_id='v69', strategy_version='69.1',
        trading_session='2026-11-24', owned_symbols={'AAPL', 'QQQ'}, now=NOW)
    identity = create_strategy_plan(executor, **args)
    assert create_strategy_plan(executor, **args) == identity
    run(executor, identity)
    assert [(i.instrument_id, i.quantity) for i in broker.posts] == [('AAPL', D(1))]
    request = store.plan(identity)['request']
    assert request['signal_inputs']['strategy_state'] == decision['state']
    assert request['signal_inputs']['original_orders'] == decision['orders']
    assert request['quantity_deltas'] == {'AAPL': D(1)}
    suppressed = dict(decision, weights=None, orders=[])
    assert create_strategy_plan(executor, **dict(args, decision=suppressed)) is None
    changed = dict(decision, state={'last_week': [2026, 49]})
    with pytest.raises(ValueError, match='different targets'):
        create_strategy_plan(executor, **dict(args, decision=changed))


def test_explicit_strategy_sell_quantity_cannot_adopt_foreign_inventory(setup):
    broker, store, executor = setup
    broker.positions = {'AAPL': D(3)}
    with pytest.raises(ValueError, match='exceeds owned'):
        create(executor, quantity_deltas={'AAPL': D(-1)})
    assert not broker.posts


def test_conflicting_broker_event_does_not_mutate_owned_ledger(setup):
    broker, store, executor = setup
    broker.mode = 'partial'
    identity = create(executor)
    run(executor, identity)
    order = broker.posts[0]
    original = broker.events[order.client_order_id]
    broker.events[order.client_order_id] = replace(original, cumulative_filled_quantity=D(1))
    with pytest.raises(ValueError, match='identity changed'):
        run(executor, identity)
    broker.events[order.client_order_id] = original
    assert store.orders(identity)[0]['record'].snapshot.cumulative_filled_quantity == order.quantity / 2
