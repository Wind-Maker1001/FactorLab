from contextlib import closing
from datetime import timedelta
from decimal import Decimal as D
import json
import sqlite3
from types import SimpleNamespace

import pytest

from factorlab.integrations.binance_futures_trading import demo_cli
from factorlab.integrations.binance_futures_trading.demo_instance_execution import DemoInstanceExecutionAdapter
from factorlab.integrations.binance_futures_trading.demo_instance_owner import DemoInstanceOwner
from factorlab.integrations.binance_futures_trading.demo_plan_retirement import RetirementEvidence, read_existing
from factorlab.integrations.binance_futures_trading.protocol import ExchangeError
from factorlab.trading.portfolio_execution import OrderAbsent, PortfolioExecutor, PortfolioStore, SubmissionNotAttempted
from factorlab.trading.storage import PaperStore, dumps
from test_binance_demo_execution import NOW, intent


class Reads:
    def __init__(self, protocol=None):
        self.calls = []
        self.protocol = protocol

    def sync_time(self):
        self.calls.append(('GET', '/fapi/v1/time'))

    def request(self, method, path, parameters):
        assert method == 'GET'
        self.calls.append((method, path, parameters))
        raise ExchangeError(-2013, 400, 'ORDER_NOT_FOUND')


def test_cli_retirement_diverts_before_runtime_or_state_root(monkeypatch, capsys):
    from factorlab.integrations.binance_futures_trading import demo_plan_retirement
    monkeypatch.setattr(demo_cli, 'DemoRuntime', lambda *args: pytest.fail('runtime construction'))
    monkeypatch.setattr(demo_cli, 'state_root', lambda: pytest.fail('state root creation'))
    monkeypatch.setattr(demo_cli, 'DemoCredentialStore', lambda: object())
    monkeypatch.setattr(demo_plan_retirement, 'run', lambda args, store, requests:
                        dict(status='DEMO_PLAN_RETIREMENT_PREVIEW', apply=args.apply))
    assert demo_cli.main(['retire-plan', '--plan-id', 'full-plan', '--account-id', 'account',
        '--instance-id', 'instance', '--allocation-id', 'allocation', '--decision-id', 'decision',
        '--reason', 'obsolete', '--client-order-id', 'original']) == 0
    assert json.loads(capsys.readouterr().out)['apply'] is False


def test_get_absence_requires_missing_protocol_record(tmp_path):
    with closing(sqlite3.connect(tmp_path / 'protocol.sqlite3')) as db:
        db.execute('CREATE TABLE futures_orders (id TEXT PRIMARY KEY)')
        child = SimpleNamespace(snapshot=SimpleNamespace(intent=intent('original'),
                                status=SimpleNamespace(value='NEW'), cumulative_filled_quantity=D(0)))
        client = Reads()
        evidence = RetirementEvidence(client, db, [dict(record=child)])
        with pytest.raises(SubmissionNotAttempted):
            evidence.query_order('original')
        db.execute('INSERT INTO futures_orders VALUES(?)', ('original',))
        with pytest.raises(OrderAbsent) as failure:
            evidence.query_order('original')
        assert not isinstance(failure.value, SubmissionNotAttempted)
        assert evidence.evidence['original']['status'] == 'ABSENT_WITH_PROTOCOL_RECORD'
        assert all(call[0] == 'GET' for call in client.calls)


def test_read_existing_does_not_create_missing_ledger(tmp_path):
    path = tmp_path / 'missing.sqlite3'
    with pytest.raises(sqlite3.OperationalError):
        read_existing(path)
    assert not path.exists()


def test_owner_projects_only_complete_retirement_and_retries(tmp_path):
    with closing(PaperStore(tmp_path / 'outbox.sqlite3')) as outbox:
        outbox.db.execute('CREATE TABLE demo_instance_outbox (id TEXT PRIMARY KEY,payload TEXT,completed INTEGER)')
        outbox.db.execute('INSERT INTO demo_instance_outbox VALUES(?,?,0)', ('decision', '{}'))
        phase = ['WAITING']
        executor = SimpleNamespace(store=SimpleNamespace(plan=lambda key:
            dict(request=dict(rebalance_id='decision'))),
            retire_unsubmitted=lambda key, reason: SimpleNamespace(phase=phase[0]))
        DemoInstanceOwner.retire_plan(executor, outbox, 'plan', decision_id='decision', reason='obsolete')
        assert outbox.db.execute('SELECT completed FROM demo_instance_outbox').fetchone() == (0,)
        phase[0] = 'COMPLETE'
        for _ in range(2):
            DemoInstanceOwner.retire_plan(executor, outbox, 'plan', decision_id='decision', reason='obsolete')
        assert outbox.db.execute('SELECT completed FROM demo_instance_outbox').fetchone() == (2,)


def test_nine_unattempted_and_one_attempted_retire_without_account_recovery(tmp_path):
    from factorlab.integrations.binance_futures_trading.demo_portfolio_adapter import DemoPortfolioAdapter
    from factorlab.trading import OrderStatus
    from test_binance_demo_execution import setup
    adapter, gateway, controller, fake = setup()
    session = SimpleNamespace(adapter=adapter, gateway=gateway, controller=controller,
        _protocol_ids=lambda: set(), _require_absent=lambda *args, **kwargs: None)
    try:
        with closing(PortfolioStore(tmp_path / 'capital.sqlite3')) as capital:
            executor = PortfolioExecutor(DemoPortfolioAdapter(session, capability=lambda *args:
                pytest.fail('no write authority')), capital, quote_currency='USDT', clock=lambda: NOW)
            executor.capital_policy.configure(account_id=adapter.account_id, currency='USDT',
                budget=D(100), fee_rate=D(0))
            executor.allocate(account_id=adapter.account_id, strategy_id='one', allocation_id='funded',
                capital=D(100), initial_cash=D(100), official_equity=D(1000))
            executor.capital_policy.bind(account_id=adapter.account_id, strategy_id='one',
                instance_id='one', allocation_id='funded')
            children = [intent('original-' + str(index), limit='100', quantity='.05') for index in range(10)]
            plan_id = executor.create(account_id=adapter.account_id, strategy_id='one',
                strategy_version='package', trading_session='bar', weights={}, owned_symbols=['NVDAUSDT'],
                now=NOW, rebalance_id='decision', direct_orders=[(child, D(100)) for child in children],
                concurrent_direct_orders=True)
            attempted = capital.orders(plan_id)[-1]
            attempted['attempted'] = True
            with capital.transaction():
                capital.save_order(attempted)
            controller.store.db.execute('CREATE TABLE demo_instance_outbox (id TEXT PRIMARY KEY,payload TEXT,completed INTEGER)')
            controller.store.db.execute('INSERT INTO demo_instance_outbox VALUES(?,?,0)', ('decision', '{}'))
            reads = Reads()
            broker = RetirementEvidence(reads, adapter.db, capital.orders(plan_id))
            executor.adapter = broker
            before_cash = capital.cash(adapter.account_id, 'one', reserve=False)
            for _ in range(2):
                result = DemoInstanceOwner.retire_plan(executor, controller.store, plan_id,
                    decision_id='decision', reason='obsolete')
                assert result.phase == 'COMPLETE'
            assert all(child['record'].snapshot.status is OrderStatus.CANCELED for child in capital.orders(plan_id))
            assert capital.cash(adapter.account_id, 'one', reserve=False) == before_cash
            assert controller.store.db.execute('SELECT completed FROM demo_instance_outbox').fetchone() == (2,)
            assert len([call for call in reads.calls if call[1] == '/fapi/v1/order']) == 10
            assert len(capital.confirmations(plan_id)) == 10
    finally:
        controller.store.close()
        adapter.store.close()


@pytest.fixture(params=['root', 'journal'])
def retirement_state(tmp_path, request):
    from factorlab.integrations.binance_futures_trading.demo_portfolio_adapter import DemoPortfolioAdapter
    from factorlab.integrations.binance_futures_trading.demo_runtime import journal_id
    from factorlab.integrations.binance_futures_trading.protocol import Credentials, Environment, credential_account_id
    from test_binance_demo_execution import setup
    credential = Credentials('demo-key', 'demo-secret', Environment.DEMO)
    account_id = credential_account_id(Environment.DEMO, credential.key)
    directory = tmp_path / journal_id(account_id)
    directory.mkdir()
    adapter, gateway, controller, fake = setup(directory / 'protocol.sqlite3', directory / 'controller.sqlite3')
    session = SimpleNamespace(adapter=adapter, gateway=gateway, controller=controller,
        _protocol_ids=lambda: set(), _require_absent=lambda *args, **kwargs: None)
    capital_path = (tmp_path if request.param == 'root' else directory) / 'portfolio.sqlite3'
    capital = PortfolioStore(capital_path)
    executor = PortfolioExecutor(DemoPortfolioAdapter(session, capability=lambda *args:
        pytest.fail('write authorization')), capital, quote_currency='USDT', clock=lambda: NOW)
    executor.capital_policy.configure(account_id=account_id, currency='USDT', budget=D(100), fee_rate=D(0))
    executor.allocate(account_id=account_id, strategy_id='one', allocation_id='funded', capital=D(100),
        initial_cash=D(100), official_equity=D(1000))
    executor.capital_policy.bind(account_id=account_id, strategy_id='one', instance_id='one', allocation_id='funded')
    execution = DemoInstanceExecutionAdapter(session, executor=executor)
    binding = dict(account_id=account_id, instance_id='one', allocation_id='funded', market='BINANCE_USDM')
    controller.store.record_metadata('demo:instance:one', dict(binding=binding, symbols=['NVDAUSDT']))
    children = [intent('original-' + str(index), limit='100', quantity='.05') for index in range(10)]
    plan_id = executor.create(account_id=account_id, strategy_id='one', strategy_version='package',
        trading_session='bar', weights={}, owned_symbols=['NVDAUSDT'], now=NOW, rebalance_id='decision',
        direct_orders=[(child, D(100)) for child in children], concurrent_direct_orders=True)
    attempted = capital.orders(plan_id)[-1]
    attempted['attempted'] = True
    with capital.transaction():
        capital.save_order(attempted)
    receipt = dict(binding=binding, package_id='package', event_id='bar', input_identity='input',
        event=dict(data_type='closed_bar'), decision=dict(kind='orders'))
    controller.store.db.execute('INSERT INTO demo_instance_outbox VALUES(?,?,0)',
        ('decision', dumps(dict(receipt=receipt, intents=children, cancellations=[]))))
    controller.store.db.commit()
    configuration = dict(version=1, environment='DEMO', host=Environment.DEMO.host,
        credential_reference='synthetic', symbols=['NVDAUSDT'], account_id=account_id,
        journal_id=journal_id(account_id))
    store = SimpleNamespace(reference='synthetic', read_config=lambda: configuration, read=lambda: credential)
    args = SimpleNamespace(plan_id=plan_id, decision_id='decision', account_id=account_id,
        instance_id='one', allocation_id='funded', client_order_id=[child.client_order_id for child in children],
        reason='obsolete', apply=False)
    yield SimpleNamespace(root=tmp_path, directory=directory, store=store, args=args,
        capital=capital, capital_path=capital_path, controller=controller.store, protocol=adapter.db)
    capital.close()
    controller.store.close()
    adapter.store.close()


@pytest.mark.parametrize('apply', [False, True])
@pytest.mark.parametrize('second_ledger', ['duplicate', 'other-account', 'empty'])
def test_run_refuses_two_portfolio_locations(retirement_state, apply, second_ledger):
    from factorlab.integrations.binance_futures_trading.demo_plan_retirement import run
    from factorlab.integrations.binance_futures_trading.protocol import SafetyBlocked
    state = retirement_state
    other_path = (state.directory if state.capital_path.parent == state.root else state.root) / 'portfolio.sqlite3'
    with closing(sqlite3.connect(other_path)) as other:
        if second_ledger != 'empty':
            state.capital.db.backup(other)
            if second_ledger == 'other-account':
                other.execute('UPDATE portfolio_plans SET account=?', ('another-account',))
                other.commit()
    state.args.apply = apply
    before = tuple(state.capital.db.iterdump()), tuple(state.controller.db.iterdump())
    with pytest.raises(SafetyBlocked, match='ambiguous retirement portfolio'):
        run(state.args, state.store, {}, root=state.root, client_factory=lambda *args: pytest.fail('no GET'))
    assert before == (tuple(state.capital.db.iterdump()), tuple(state.controller.db.iterdump()))


@pytest.mark.parametrize('apply', [False, True])
@pytest.mark.parametrize('missing', ['portfolio', 'controller', 'protocol'])
def test_run_missing_ledger_does_not_create_database(retirement_state, apply, missing):
    from factorlab.integrations.binance_futures_trading.demo_plan_retirement import run
    from factorlab.integrations.binance_futures_trading.protocol import SafetyBlocked
    state = retirement_state
    state.capital.close()
    state.controller.close()
    state.protocol.close()
    path = state.capital_path if missing == 'portfolio' else state.directory / (missing + '.sqlite3')
    path.unlink()
    before = set(state.root.rglob('*.sqlite3'))
    state.args.apply = apply
    with pytest.raises((SafetyBlocked, sqlite3.OperationalError)):
        run(state.args, state.store, {}, root=state.root, client_factory=lambda *args: pytest.fail('no GET'))
    assert not path.exists()
    assert set(state.root.rglob('*.sqlite3')) == before


@pytest.mark.parametrize('apply', [False, True])
@pytest.mark.parametrize('mismatch', ['binding', 'protocol', 'portfolio'])
def test_run_rejects_persisted_account_mismatch(retirement_state, apply, mismatch):
    from factorlab.integrations.binance_futures_trading.demo_plan_retirement import run
    from factorlab.integrations.binance_futures_trading.protocol import SafetyBlocked
    state = retirement_state
    if mismatch == 'binding':
        state.store.read_config()['account_id'] = 'other-account'
    elif mismatch == 'protocol':
        state.protocol.execute('UPDATE futures_meta SET account=?', ('other-account',))
        state.protocol.commit()
    else:
        plan = state.capital.plan(state.args.plan_id)
        plan['request']['account'] = 'other-account'
        with state.capital.transaction():
            state.capital.save_plan(plan)
    state.args.apply = apply
    before = tuple(state.capital.db.iterdump()), tuple(state.controller.db.iterdump())
    with pytest.raises(SafetyBlocked, match='mismatch'):
        run(state.args, state.store, {}, root=state.root, client_factory=lambda *args: pytest.fail('no GET'))
    assert before == (tuple(state.capital.db.iterdump()), tuple(state.controller.db.iterdump()))


def test_cli_preview_apply_original_ids_and_get_only(retirement_state, monkeypatch, capsys):
    from factorlab.integrations.binance_futures_trading.fake import FakeTransport
    from factorlab.integrations.binance_futures_trading.protocol import ReadOnlyNetworkTransport
    from factorlab.trading import OrderStatus
    state = retirement_state
    transport = FakeTransport()

    def read_only(_, request, timeout):
        assert request.method == 'GET'
        assert request.path in {'/fapi/v1/time', '/fapi/v1/order'}
        return transport(request, timeout)

    monkeypatch.setenv('FACTORLAB_DEMO_STATE_ROOT', str(state.root))
    monkeypatch.setattr(demo_cli, 'DemoCredentialStore', lambda: state.store)
    monkeypatch.setattr(ReadOnlyNetworkTransport, '__call__', read_only)
    monkeypatch.setattr('factorlab.integrations.binance_futures_trading.protocol.build_opener',
        lambda *args: pytest.fail('no network'))
    monkeypatch.setattr(demo_cli, 'DemoRuntime', lambda *args: pytest.fail('no runtime'))
    argv = ['retire-plan']
    for field in ('plan_id', 'account_id', 'instance_id', 'allocation_id', 'decision_id', 'reason'):
        argv.extend(['--' + field.replace('_', '-'), getattr(state.args, field)])
    for key in state.args.client_order_id:
        argv.extend(['--client-order-id', key])
    before = tuple(state.capital.db.iterdump()), tuple(state.controller.db.iterdump()), tuple(state.protocol.iterdump())
    assert demo_cli.main(argv) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview['status'] == 'DEMO_PLAN_RETIREMENT_PREVIEW' and preview['ready']
    assert set(preview['orders']) == set(state.args.client_order_id)
    assert preview['requests'] == dict(GET=11, POST=0, DELETE=0)
    assert before == (tuple(state.capital.db.iterdump()), tuple(state.controller.db.iterdump()), tuple(state.protocol.iterdump()))
    for expected_gets in (11, 0):
        assert demo_cli.main([*argv, '--apply']) == 0
        result = json.loads(capsys.readouterr().out)
        assert result['status'] == 'DEMO_PLAN_RETIRED'
        assert result['requests'] == dict(GET=expected_gets, POST=0, DELETE=0)
        assert set(result['orders']) == set(state.args.client_order_id)
        assert result['phase'] == 'COMPLETE' and result['outbox_completed'] == 2
    assert all(child['record'].snapshot.status is OrderStatus.CANCELED
               for child in state.capital.orders(state.args.plan_id))
    assert len(state.capital.confirmations(state.args.plan_id)) == 10
    queried = [parameters['origClientOrderId'][0] for _, path, parameters in transport.calls
               if path == '/fapi/v1/order']
    assert sorted(queried) == sorted(state.args.client_order_id * 2)


def test_run_readonly_preview_and_apply_nine_plus_one(retirement_state):
    from factorlab.integrations.binance_futures_trading.demo_plan_retirement import run
    state = retirement_state
    reads = Reads()
    factory = lambda credential, requests: reads
    before = tuple(state.capital.db.iterdump()), tuple(state.controller.db.iterdump()), tuple(state.protocol.iterdump())
    preview = run(state.args, state.store, {}, root=state.root, client_factory=factory)
    assert preview['ready']
    assert len(preview['orders']) == 10
    assert before == (tuple(state.capital.db.iterdump()), tuple(state.controller.db.iterdump()), tuple(state.protocol.iterdump()))
    state.args.apply = True
    applied = run(state.args, state.store, {}, root=state.root, client_factory=factory)
    assert applied['status'] == 'DEMO_PLAN_RETIRED'
    assert applied['outbox_completed'] == 2
    assert run(state.args, state.store, {}, root=state.root, client_factory=factory)['status'] == 'DEMO_PLAN_RETIRED'
    assert all(call[0] == 'GET' for call in reads.calls)


@pytest.mark.parametrize('field,value', [('account_id', 'wrong'), ('allocation_id', 'wrong'),
    ('instance_id', 'wrong'), ('decision_id', 'wrong'), ('client_order_id', ['wrong'])])
def test_run_rejects_identity_mismatch_without_freeze(retirement_state, field, value):
    from factorlab.integrations.binance_futures_trading.demo_plan_retirement import run
    from factorlab.integrations.binance_futures_trading.protocol import SafetyBlocked
    state = retirement_state
    setattr(state.args, field, value)
    state.args.apply = True
    with pytest.raises(SafetyBlocked):
        run(state.args, state.store, {}, root=state.root, client_factory=lambda *args: pytest.fail('no GET'))
    plan = state.capital.db.execute('SELECT payload FROM portfolio_plans').fetchone()[0]
    assert 'stop_reason' not in json.loads(plan)


def test_run_refuses_concurrent_owner(retirement_state):
    from factorlab.integrations.binance_futures_trading.demo_plan_retirement import run
    from factorlab.integrations.binance_futures_trading.demo_runtime import operator_lock
    from factorlab.integrations.binance_futures_trading.protocol import SafetyBlocked
    state = retirement_state
    with operator_lock(state.root):
        with pytest.raises(SafetyBlocked, match='another Demo session'):
            run(state.args, state.store, {}, root=state.root, client_factory=lambda *args: pytest.fail('no GET'))


@pytest.mark.parametrize('prepared', [False, True])
def test_expired_new_target_closes_outbox_and_accepts_next_signal(tmp_path, prepared):
    from tests.trading.test_futures_signed_portfolio import engine
    from factorlab.trading import Market
    exchange, capital, executor = engine(tmp_path)
    with closing(PaperStore(tmp_path / 'expiry-owner.sqlite3')) as protocol:
        session = SimpleNamespace(controller=SimpleNamespace(store=protocol, broker=SimpleNamespace(
            state=SimpleNamespace(orders={}))), adapter=SimpleNamespace(account_id='demo'),
            symbol_context=lambda symbol: SimpleNamespace(rules=SimpleNamespace(
                filters={'LOT_SIZE': {'stepSize': '1'}})),
            _fresh_book=lambda **kwargs: dict(askPrice=exchange.mark, bidPrice=exchange.mark,
                time_utc=exchange.now), _now=lambda: exchange.now, limit_price=lambda *args: D(10))
        execution = DemoInstanceExecutionAdapter(session, executor=executor)
        owner = DemoInstanceOwner(session, execution)
        binding = dict(market=Market.BINANCE_USDM.value, account_id='demo', strategy_id='alpha',
            instance_id='alpha', allocation_id='alpha-usdt')
        spec = SimpleNamespace(account_id='demo', market=Market.BINANCE_USDM.value, strategy_id='alpha',
            symbols=['A', 'B'], capital=dict(currency='USDT', requested=D(100)),
            data=dict(data_types=['closed_bar']), schedule=dict(kind='interval', interval_seconds=60),
            execution=dict(shorting=True, order_types=['LIMIT'], time_in_force=['GTC']))
        receipt = dict(binding=binding, package_id='package', input_identity='input', event_id='old',
            event=dict(data_type='closed_bar', valid_until=exchange.now),
            decision=dict(kind='target_weights', targets={'A': D('-.5')}, orders=[], cancellations=[]))
        try:
            execution.qualify(spec, binding, {})
            execution.execute(receipt)
            decision_id = protocol.db.execute('SELECT id FROM demo_instance_outbox').fetchone()[0]
            if prepared:
                execution.prepare_plan(decision_id, now=exchange.now)
            assert execution.advance(decision_id, equity=D(1000), quotes={}, rules={}, now=exchange.now) is None
            owner.advance(equity=D(1000), quotes={}, rules={}, now=exchange.now)
            assert protocol.db.execute('SELECT completed FROM demo_instance_outbox WHERE id=?',
                (decision_id,)).fetchone() == (2,)
            fresh = dict(receipt, event_id='new', event=dict(data_type='closed_bar',
                valid_until=exchange.now + timedelta(seconds=60)))
            execution.execute(fresh)
            assert protocol.db.execute('SELECT count(*) FROM demo_instance_outbox WHERE completed=0').fetchone() == (1,)
            assert not exchange.posts
        finally:
            capital.close()


@pytest.mark.parametrize('recovery', ['retry', 'restart', 'external', 'retirement'])
@pytest.mark.parametrize('deadline_kind', ['closed_bar', 'task'])
def test_expiry_cleanup_recovery_preserves_retirement_identity(tmp_path, recovery, deadline_kind):
    from tests.trading.test_futures_signed_portfolio import engine
    from factorlab.trading.portfolio_execution import ExecutionQuote, InstrumentRules
    from factorlab.trading import Market, OrderStatus
    exchange, capital, executor = engine(tmp_path)
    protocol = PaperStore(tmp_path / 'expiry-owner.sqlite3')
    session = SimpleNamespace(controller=SimpleNamespace(store=protocol, broker=SimpleNamespace(
        state=SimpleNamespace(orders={}))), adapter=SimpleNamespace(account_id='demo'),
        symbol_context=lambda symbol: SimpleNamespace(rules=SimpleNamespace(
            filters={'LOT_SIZE': {'stepSize': '1'}})),
        _fresh_book=lambda **kwargs: dict(askPrice=exchange.mark, bidPrice=exchange.mark,
            time_utc=exchange.now), _now=lambda: exchange.now, limit_price=lambda *args: D(10))
    binding = dict(market=Market.BINANCE_USDM.value, account_id='demo', strategy_id='alpha',
        instance_id='alpha', allocation_id='alpha-usdt')
    spec = SimpleNamespace(account_id='demo', market=Market.BINANCE_USDM.value, strategy_id='alpha',
        symbols=['A', 'B'], capital=dict(currency='USDT', requested=D(100)),
        data=dict(data_types=['closed_bar']), schedule=dict(kind='interval', interval_seconds=60),
        execution=dict(shorting=True, order_types=['LIMIT'], time_in_force=['GTC']))
    receipt = dict(binding=binding, package_id='package', input_identity='input', event_id='old',
        event=dict(data_type='closed_bar', task=None, valid_until=exchange.now + timedelta(seconds=1)),
        decision=dict(kind='target_weights', targets={'A': D('-.5')}, orders=[], cancellations=[]))
    if deadline_kind == 'task':
        receipt['event'] = dict(task=dict(valid_until=exchange.now + timedelta(seconds=1)))
    deletes = []
    cancel = exchange.cancel_order
    def cancel_once_timeout(key):
        deletes.append(key)
        if len(deletes) == 1:
            raise TimeoutError('cancel acknowledgement unavailable')
        return cancel(key)
    exchange.cancel_order = cancel_once_timeout
    try:
        execution = DemoInstanceExecutionAdapter(session, executor=executor)
        execution.qualify(spec, binding, {})
        execution.execute(receipt)
        decision_id = protocol.db.execute('SELECT id FROM demo_instance_outbox').fetchone()[0]
        plan_id = execution.prepare_plan(decision_id, now=exchange.now)
        exchange.mode = 'partial'
        execution.advance(decision_id, equity=D(1000),
            quotes={symbol: ExecutionQuote(symbol, exchange.mark, exchange.mark, exchange.now,
                exchange.now, 'old', 'offline') for symbol in ('A', 'B')},
            rules={symbol: InstrumentRules(D(1), D(1), time_in_force='GTC') for symbol in ('A', 'B')},
            now=exchange.now)
        child_id = exchange.posts[0].client_order_id
        assert len(exchange.posts) == 1
        if recovery == 'retirement':
            query = exchange.query_order
            def inspect_freeze(key):
                persisted = capital.plan(plan_id)
                assert persisted['retirement_mode'] == 'UNSUBMITTED_ONLY'
                assert persisted['stop_reason'] == 'EXPIRED_REBALANCE'
                return query(key)
            exchange.query_order = inspect_freeze
            for _ in range(2):
                result = DemoInstanceOwner.retire_plan(executor, protocol, plan_id,
                    decision_id=decision_id, reason='EXPIRED_REBALANCE')
                assert result.phase == 'WAITING'
            exchange.query_order = query
            with pytest.raises(ValueError, match='explicit retirement requires unsubmitted-only cleanup'):
                executor.expire(plan_id)
        exchange.now += timedelta(seconds=2)
        owner = DemoInstanceOwner(session, execution)
        owner.advance(equity=D(1000), quotes={}, rules={}, now=exchange.now)
        assert protocol.db.execute('SELECT completed FROM demo_instance_outbox').fetchone() == (0,)
        assert capital.plan(plan_id)['phase'] == 'WAITING'
        assert capital.plan(plan_id)['stop_reason'] == 'EXPIRED_REBALANCE'
        assert len(deletes) == (0 if recovery == 'retirement' else 1)
        assert execution.advance(decision_id, equity=D(1000), quotes={}, rules={}, now=exchange.now) is None
        if recovery in {'restart', 'retirement'}:
            capital.close()
            protocol.close()
            capital = PortfolioStore(tmp_path / 'futures.sqlite')
            protocol = PaperStore(tmp_path / 'expiry-owner.sqlite3')
            executor = PortfolioExecutor(exchange, capital, quote_currency='USDT', clock=lambda: exchange.now)
            session = SimpleNamespace(controller=SimpleNamespace(store=protocol, broker=session.controller.broker),
                adapter=session.adapter, symbol_context=session.symbol_context, _fresh_book=session._fresh_book,
                _now=session._now, limit_price=session.limit_price)
            execution = DemoInstanceExecutionAdapter(session, executor=executor)
            owner = DemoInstanceOwner(session, execution)
        if recovery == 'external':
            exchange.confirm(child_id, exchange.events[child_id].cumulative_filled_quantity, OrderStatus.CANCELED)
            owner.reconcile()
        for _ in range(2):
            owner.advance(equity=D(1000), quotes={}, rules={}, now=exchange.now)
        assert len(exchange.posts) == 1
        if recovery == 'retirement':
            assert not deletes
            assert capital.plan(plan_id)['retirement_mode'] == 'UNSUBMITTED_ONLY'
            assert protocol.db.execute('SELECT completed FROM demo_instance_outbox').fetchone() == (0,)
        else:
            assert len(deletes) == (1 if recovery == 'external' else 2)
            assert capital.plan(plan_id)['phase'] == 'COMPLETE'
            assert protocol.db.execute('SELECT completed FROM demo_instance_outbox').fetchone() == (2,)
            execution.execute(dict(receipt, event_id='new', event=dict(data_type='closed_bar',
                valid_until=exchange.now + timedelta(minutes=1))))
            assert protocol.db.execute('SELECT count(*) FROM demo_instance_outbox WHERE completed=0').fetchone() == (1,)
    finally:
        capital.close()
        protocol.close()


@pytest.mark.parametrize('deadline_kind', ['closed_bar', 'task', 'both'])
@pytest.mark.parametrize('crossing', ['query', 'first_post', 'late_admission', 'legacy'])
def test_deadline_checked_at_each_submission(tmp_path, deadline_kind, crossing):
    from tests.trading.test_futures_signed_portfolio import engine
    from factorlab.trading.portfolio_execution import ExecutionQuote, InstrumentRules
    from factorlab.trading import Market
    exchange, capital, executor = engine(tmp_path)
    with closing(PaperStore(tmp_path / 'deadline-owner.sqlite3')) as protocol:
        session = SimpleNamespace(controller=SimpleNamespace(store=protocol, broker=SimpleNamespace(
            state=SimpleNamespace(orders={}))), adapter=SimpleNamespace(account_id='demo'),
            symbol_context=lambda symbol: SimpleNamespace(rules=SimpleNamespace(
                filters={'LOT_SIZE': {'stepSize': '1'}})),
            _fresh_book=lambda **kwargs: dict(askPrice=exchange.mark, bidPrice=exchange.mark,
                time_utc=exchange.now), _now=lambda: exchange.now, limit_price=lambda *args: D(10))
        execution = DemoInstanceExecutionAdapter(session, executor=executor)
        owner = DemoInstanceOwner(session, execution)
        binding = dict(market=Market.BINANCE_USDM.value, account_id='demo', strategy_id='alpha',
            instance_id='alpha', allocation_id='alpha-usdt')
        spec = SimpleNamespace(account_id='demo', market=Market.BINANCE_USDM.value, strategy_id='alpha',
            symbols=['A', 'B'], capital=dict(currency='USDT', requested=D(100)),
            data=dict(data_types=['closed_bar']), schedule=dict(kind='interval', interval_seconds=60),
            execution=dict(shorting=True, order_types=['LIMIT'], time_in_force=['GTC']))
        deadline = exchange.now + timedelta(seconds=1)
        event = (dict(data_type='closed_bar', task=None, valid_until=deadline)
            if deadline_kind == 'closed_bar' else dict(task=dict(valid_until=deadline.isoformat())))
        if deadline_kind == 'both':
            event['valid_until'] = deadline + timedelta(minutes=1)
        receipt = dict(binding=binding, package_id='package', input_identity='input', event_id='old',
            event=event, decision=dict(kind='target_weights', targets={'A': D('-.2'), 'B': D('-.2')},
                orders=[], cancellations=[]))
        try:
            execution.qualify(spec, binding, {})
            execution.execute(receipt)
            decision_id = protocol.db.execute('SELECT id FROM demo_instance_outbox').fetchone()[0]
            plan_id = execution.prepare_plan(decision_id, now=exchange.now)
            if crossing == 'legacy':
                with capital.transaction():
                    plan = capital.plan(plan_id)
                    plan['request'].pop('submission_deadline')
                    capital.save_plan(plan)
            original_query, submit = exchange.query_order, exchange.submit_order
            def query(key):
                try:
                    return original_query(key)
                except OrderAbsent as error:
                    raise SubmissionNotAttempted(key) from error
            exchange.query_order = query
            def query_across_deadline(key):
                exchange.now = deadline
                return query(key)
            def post_across_deadline(intent):
                assert exchange.now < deadline
                result = submit(intent)
                exchange.now = deadline
                return result
            def admit_across_deadline(intent, admit):
                exchange.now = deadline
                admit(exchange.read_account())
                pytest.fail('expired late admission reached submission')
            if crossing == 'query':
                exchange.query_order = query_across_deadline
            elif crossing in {'first_post', 'legacy'}:
                exchange.submit_order = post_across_deadline
            else:
                exchange.submit_risk_checked = admit_across_deadline
            at = exchange.now
            execution.advance(decision_id, equity=D(1000),
                quotes={symbol: ExecutionQuote(symbol, exchange.mark, exchange.mark, at, at, 'old', 'offline')
                    for symbol in ('A', 'B')},
                rules={symbol: InstrumentRules(D(1), D(1), time_in_force='GTC') for symbol in ('A', 'B')}, now=at)
            assert len(exchange.posts) == (1 if crossing in {'first_post', 'legacy'} else 0)
            from factorlab.time_utils import utc_instant
            assert utc_instant(capital.plan(plan_id)['request']['submission_deadline']) == utc_instant(deadline)
            owner.advance(equity=D(1000), quotes={}, rules={}, now=exchange.now)
            assert protocol.db.execute('SELECT completed FROM demo_instance_outbox').fetchone() == (2,)
            assert len(exchange.posts) == (1 if crossing in {'first_post', 'legacy'} else 0)
            execution.execute(dict(receipt, event_id='fresh', event=dict(valid_until=deadline + timedelta(minutes=1))))
            assert protocol.db.execute('SELECT count(*) FROM demo_instance_outbox WHERE completed=0').fetchone() == (1,)
        finally:
            capital.close()


def test_run_leaves_other_plan_and_outbox_unchanged(retirement_state):
    from factorlab.integrations.binance_futures_trading.demo_plan_retirement import run
    from factorlab.trading.portfolio_execution import plan_identity
    from factorlab.trading.storage import decode
    state = retirement_state
    original = state.capital.plan(state.args.plan_id)
    other = dict(original, id=plan_identity(state.args.account_id, 'one', 'other-bar', 'other-decision'),
        request=dict(original['request'], session='other-bar', rebalance_id='other-decision'))
    state.capital.db.execute('INSERT INTO portfolio_plans VALUES(?,?,?,?,?)',
        (other['id'], state.args.account_id, 'one', 'other-bar', dumps(other)))
    accepted = decode(json.loads(state.controller.db.execute(
        'SELECT payload FROM demo_instance_outbox WHERE id=?', ('decision',)).fetchone()[0]))
    accepted['receipt']['event_id'] = 'other-bar'
    state.controller.db.execute('INSERT INTO demo_instance_outbox VALUES(?,?,0)', ('other-decision', dumps(accepted)))
    state.capital.db.commit()
    state.controller.db.commit()
    plan_before = state.capital.db.execute('SELECT payload FROM portfolio_plans WHERE id=?', (other['id'],)).fetchone()
    outbox_before = state.controller.db.execute('SELECT payload,completed FROM demo_instance_outbox WHERE id=?', ('other-decision',)).fetchone()
    state.args.apply = True
    assert run(state.args, state.store, {}, root=state.root, client_factory=lambda *args: Reads())['status'] == 'DEMO_PLAN_RETIRED'
    assert state.capital.db.execute('SELECT payload FROM portfolio_plans WHERE id=?', (other['id'],)).fetchone() == plan_before
    assert state.controller.db.execute('SELECT payload,completed FROM demo_instance_outbox WHERE id=?', ('other-decision',)).fetchone() == outbox_before


def test_run_partial_unknown_keeps_outbox_pending(retirement_state):
    from factorlab.integrations.binance_futures_trading.demo_plan_retirement import run
    state = retirement_state
    class PartialReads(Reads):
        def request(self, method, path, parameters):
            assert state.capital.plan(state.args.plan_id)['retirement_mode'] == 'UNSUBMITTED_ONLY'
            if parameters['origClientOrderId'] == 'original-9':
                raise TimeoutError('unknown original order')
            return super().request(method, path, parameters)
    state.args.apply = True
    result = run(state.args, state.store, {}, root=state.root, client_factory=lambda *args: PartialReads())
    assert result['status'] == 'DEMO_PLAN_RETIREMENT_WAITING'
    assert result['outbox_completed'] == 0
    assert state.capital.plan(state.args.plan_id)['stop_reason'] == 'obsolete'
    child = state.capital.portfolio_order('original-9')
    assert child['record'].snapshot.cumulative_filled_quantity == 0
    assert child['record'].snapshot.status.value == 'NEW'
    assert child['attempted']


def test_run_rejects_conflicting_owned_intent(retirement_state):
    from dataclasses import replace
    from factorlab.integrations.binance_futures_trading.demo_plan_retirement import run
    from factorlab.integrations.binance_futures_trading.protocol import SafetyBlocked
    state = retirement_state
    state.controller.db.execute('INSERT INTO demo_order_owners VALUES(?,?,?,?)',
        ('original-0', 'one', 'funded', 'NVDAUSDT'))
    state.controller.record_metadata('demo:owned-intent:original-0',
        replace(intent('original-0', limit='100', quantity='.05'), quantity=D('.06')))
    state.controller.db.commit()
    with pytest.raises(SafetyBlocked, match='differs from durable owned intent'):
        run(state.args, state.store, {}, root=state.root, client_factory=lambda *args: pytest.fail('no GET'))


def test_run_freeze_and_cross_ledger_crash_retries(retirement_state, monkeypatch):
    from factorlab.integrations.binance_futures_trading.demo_plan_retirement import run
    state = retirement_state
    state.args.apply = True
    original = DemoInstanceOwner.retire_plan
    def crash(executor, outbox, plan_id, *, decision_id, reason):
        executor.retire_unsubmitted(plan_id, reason=reason)
        raise RuntimeError('projection interruption')
    monkeypatch.setattr(DemoInstanceOwner, 'retire_plan', crash)
    with pytest.raises(RuntimeError, match='projection interruption'):
        run(state.args, state.store, {}, root=state.root, client_factory=lambda *args: Reads())
    assert state.controller.db.execute('SELECT completed FROM demo_instance_outbox').fetchone() == (0,)
    assert state.capital.plan(state.args.plan_id)['stop_reason'] == 'obsolete'
    monkeypatch.setattr(DemoInstanceOwner, 'retire_plan', staticmethod(original))
    assert run(state.args, state.store, {}, root=state.root, client_factory=lambda *args: Reads())['status'] == 'DEMO_PLAN_RETIRED'


def test_dispatch_gate_preserves_frozen_and_legacy_targets(tmp_path):
    from factorlab.trading.portfolio_execution import plan_identity
    with closing(PortfolioStore(tmp_path / 'capital.sqlite3')) as capital:
        execution = object.__new__(DemoInstanceExecutionAdapter)
        execution.executor = SimpleNamespace(store=capital)
        receipt = dict(binding=dict(account_id='account', instance_id='one'), package_id='package',
                       event_id='bar', event=dict(data_type='closed_bar'), decision=dict(kind='target_weights'))
        accepted = dict(receipt=receipt, quantity_deltas={})
        assert execution.dispatch_blocked('decision', accepted, now=NOW)
        receipt['event']['valid_until'] = NOW + timedelta(minutes=1)
        assert not execution.dispatch_blocked('decision', accepted, now=NOW)
        receipt['event']['valid_until'] = NOW
        assert not execution.dispatch_blocked('decision', accepted, now=NOW)
        receipt['decision']['kind'] = 'orders'
        assert not execution.dispatch_blocked('decision', accepted, now=NOW)
        key = plan_identity('account', 'one', 'bar', 'decision')
        capital.db.execute('INSERT INTO portfolio_plans VALUES(?,?,?,?,?)',
            (key, 'account', 'one', 'bar', dumps(dict(id=key, stop_reason='obsolete',
              request={}, phase='COMPLETE'))))
        assert execution.dispatch_blocked('decision', accepted, now=NOW)
        assert not execution.dispatch_blocked('decision', accepted, now=NOW, expiry_cleanup=True)
        plan = capital.plan(key)
        plan['retirement_mode'] = 'UNSUBMITTED_ONLY'
        with capital.transaction():
            capital.save_plan(plan)
        assert execution.dispatch_blocked('decision', accepted, now=NOW, expiry_cleanup=True)
        receipt['decision']['kind'] = 'target_weights'
        del receipt['event']['valid_until']
        plan.pop('retirement_mode')
        with capital.transaction():
            capital.save_plan(plan)
        assert execution.dispatch_blocked('decision', accepted, now=NOW, expiry_cleanup=True)
