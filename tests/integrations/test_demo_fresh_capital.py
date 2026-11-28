from contextlib import ExitStack, closing
from dataclasses import replace
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from factorlab.integrations.binance_futures_trading.demo_cli import open_session
from factorlab.integrations.binance_futures_trading.demo_fresh_capital import initialize, source
from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost
from factorlab.integrations.binance_futures_trading.demo_portfolio_adapter import DemoPortfolioAdapter
from factorlab.integrations.binance_futures_trading.demo_runtime import DemoRuntime
from factorlab.integrations.binance_futures_trading.protocol import SafetyBlocked
from factorlab.trading.portfolio_execution import PortfolioExecutor, PortfolioStore
from test_binance_demo_network import wired
from test_binance_demo_strategy_session import deployment


def configuration():
    return dict(allocations=[dict(instance_id=name, allocation_id=name+'-capital',
        strategy_id='acceptance', capital=D(10)) for name in ('fresh-one', 'fresh-two')],
        symbols=['NVDAUSDT'], fee_rate=D('.001'))


def shared(session):
    session.controller.store.record_metadata('demo:static-shared-account:v1',
        dict(grid=['NVDAUSDT'], portfolio=['QQQUSDT','SPYUSDT'],
             grid_budget=D(7), portfolio_budget=D(20)))


def test_fresh_baseline_replay_restart_and_host_preserve_risk(deployment):
    root, credentials, campaign, _ = deployment
    with closing(DemoRuntime(root)) as runtime:
        original = None
        for restart in (False, True):
            with open_session(root, credentials, runtime, dict(GET=0,POST=0,DELETE=0),
                              campaign=campaign) as (session, _), ExitStack() as stack:
                shared(session)
                session.gateway.recover(session.controller)
                limits = session.controller.limits
                directory = root/'fresh'
                directory.mkdir(exist_ok=True)
                store = stack.enter_context(closing(PortfolioStore(directory/'portfolio.sqlite3')))
                executor = PortfolioExecutor(DemoPortfolioAdapter(session, capability=lambda *_: None),
                    store, quote_currency='USDT', clock=session._now)
                receipt = initialize(session, executor, **configuration())
                if not restart:
                    original = receipt
                assert receipt == original
                assert initialize(session, executor, **configuration()) == receipt
                assert store.allocated_capital(session.adapter.account_id) == D(20)
                assert store.db.execute('SELECT budget FROM capital_accounts').fetchone() == ('20',)
                assert store.db.execute('SELECT count(*) FROM portfolio_allocations').fetchone()[0] == 2
                host = DemoInstanceHost(session, runtime, SimpleNamespace(instances=lambda: []),
                    directory/'releases', directory, stack, SimpleNamespace(desired=lambda: 'PAUSED'))
                host.refresh()
                assert session.controller.limits == limits
                assert source(session)['historical_capital_migration'] == 'INCOMPLETE'
                assert session.controller.store.event_payload('demo:capital-migration:source') is None
                assert session.controller.store.event_payload('demo:static-shared-account:v1') is not None


def test_fresh_baseline_recovers_after_controller_receipt_interruption(deployment, monkeypatch):
    root, credentials, campaign, _ = deployment
    with closing(DemoRuntime(root)) as runtime, open_session(root, credentials, runtime,
            dict(GET=0,POST=0,DELETE=0), campaign=campaign) as (session,_), closing(PortfolioStore(root/'portfolio.sqlite3')) as store:
        shared(session)
        session.gateway.recover(session.controller)
        executor = PortfolioExecutor(DemoPortfolioAdapter(session, capability=lambda *_: None),
            store, quote_currency='USDT', clock=session._now)
        write = session.controller.store.record_metadata
        monkeypatch.setattr(session.controller.store, 'record_metadata',
            lambda *_: (_ for _ in ()).throw(OSError('interrupted mirror')))
        with pytest.raises(OSError, match='interrupted mirror'):
            initialize(session, executor, **configuration())
        assert store.allocated_capital(session.adapter.account_id) == D(20)
        monkeypatch.setattr(session.controller.store, 'record_metadata', write)
        receipt = source(session, store)
        session.instance_owner = None
        with ExitStack() as stack:
            DemoInstanceHost(session, runtime, SimpleNamespace(instances=lambda: []), root/'releases',
                root, stack, SimpleNamespace(desired=lambda: 'PAUSED'))
        assert receipt == source(session)
        assert initialize(session, executor, **configuration()) == receipt
        assert store.db.execute('SELECT count(*) FROM portfolio_allocations').fetchone()[0] == 2
        session.controller.limits = replace(session.controller.limits, account_budget=D(47))
        with pytest.raises(SafetyBlocked, match='risk limits changed'):
            initialize(session, executor, **configuration())


def test_fresh_baseline_rolls_back_partial_public_funding(deployment, monkeypatch):
    root, credentials, campaign, _ = deployment
    with closing(DemoRuntime(root)) as runtime, open_session(root, credentials, runtime,
            dict(GET=0,POST=0,DELETE=0), campaign=campaign) as (session,_), closing(PortfolioStore(root/'portfolio.sqlite3')) as store:
        shared(session)
        session.gateway.recover(session.controller)
        executor = PortfolioExecutor(DemoPortfolioAdapter(session, capability=lambda *_: None),
            store, quote_currency='USDT', clock=session._now)
        allocate = executor.allocate
        def interrupt(**kwargs):
            allocate(**kwargs)
            raise OSError('interrupted public registration')
        monkeypatch.setattr(executor, 'allocate', interrupt)
        with pytest.raises(OSError, match='interrupted public registration'):
            initialize(session, executor, **configuration())
        assert store.allocated_capital(session.adapter.account_id) == 0
        assert store.db.execute('SELECT count(*) FROM capital_accounts').fetchone()[0] == 0
        assert source(session, store) is None
        assert source(session) is None
        monkeypatch.setattr(executor, 'allocate', allocate)
        initialize(session, executor, **configuration())
        assert store.allocated_capital(session.adapter.account_id) == D(20)


def test_reset_baseline_replay_disables_legacy_without_adopting_history(deployment):
    from factorlab.integrations.binance_futures_trading.demo_fresh_capital import legacy_disabled
    from factorlab.integrations.binance_futures_trading.demo_portfolio_consumer import DemoPortfolioConsumer
    root, credentials, campaign, _ = deployment
    with closing(DemoRuntime(root)) as runtime, open_session(root, credentials, runtime,
            dict(GET=0, POST=0, DELETE=0), campaign=campaign) as (session, _), closing(PortfolioStore(root/'portfolio.sqlite3')) as store:
        session.gateway.recover(session.controller)
        baseline = dict(account_id=session.adapter.account_id, cycle_id='reset-test',
            archive='/private/archive', legacy_consumers_disabled=True,
            wallet=session.adapter.facts.usdt()['walletBalance'],
            observed_at=session.gateway.read_account().observed_at)
        executor = PortfolioExecutor(DemoPortfolioAdapter(session, capability=lambda *_: None),
            store, quote_currency='USDT', clock=session._now)
        receipt = initialize(session, executor, **configuration(), reset_baseline=baseline)
        assert receipt['historical_capital_migration'] == 'HISTORICAL_MIGRATION_NOT_REQUIRED'
        assert receipt['declaration']['retained_legacy_capital'] == 0
        assert store.allocated_capital(session.adapter.account_id) == D(20)
        assert legacy_disabled(session)
        session._order_quote_at = session._now()
        params = dict(symbol='NVDAUSDT', newClientOrderId='old-grid-order')
        with pytest.raises(SafetyBlocked, match='only V2 instance execution'):
            session._admit_write('POST', params, None)
        admitted = []
        session._instance_guards['new-instance-order'] = lambda *args: admitted.append(args)
        session._admit_write('POST', dict(params, newClientOrderId='new-instance-order'), None)
        assert len(admitted) == 1
        assert initialize(session, executor, **configuration(), reset_baseline=baseline) == receipt
        assert session.controller.store.event_payload('demo:static-shared-account:v1') is None
        consumer = DemoPortfolioConsumer(session, runtime, root)
        (consumer.directory/'old.json').write_text('not valid JSON')
        consumer._poll()
        from factorlab.integrations.binance_futures_trading.demo_strategy_release import ReleaseConsumer
        from factorlab.integrations.binance_futures_trading.strategy_deployment import LEGACY
        def forbidden(*_):
            raise AssertionError('legacy consumer executed')
        router = object.__new__(ReleaseConsumer)
        router.base = SimpleNamespace(bridge=SimpleNamespace(session=session),
            closed_bar=forbidden, historical_bar=forbidden, quote=forbidden, maintain=forbidden)
        router.instance_host = None
        router.store = SimpleNamespace(snapshot=lambda: dict(active=LEGACY), pending=lambda: None,
            activation_callback=lambda: None)
        assert router.closed_bar(None) is False
        assert router.historical_bar(None) is False
        router.quote(None)
        router.maintain(None)
        changed = dict(baseline, cycle_id='different-cycle')
        with pytest.raises(SafetyBlocked, match='identity or risk limits changed'):
            initialize(session, executor, **configuration(), reset_baseline=changed)


@pytest.mark.parametrize('kind', ['legacy', 'wallet', 'identity', 'disabled'])
def test_reset_baseline_rejects_unproven_or_old_cycle_state(deployment, kind):
    root, credentials, campaign, _ = deployment
    with closing(DemoRuntime(root)) as runtime, open_session(root, credentials, runtime,
            dict(GET=0, POST=0, DELETE=0), campaign=campaign) as (session, _), closing(PortfolioStore(root/'portfolio.sqlite3')) as store:
        session.gateway.recover(session.controller)
        baseline = dict(account_id=session.adapter.account_id, cycle_id='reset-test',
            archive='/private/archive', legacy_consumers_disabled=True,
            wallet=session.adapter.facts.usdt()['walletBalance'],
            observed_at=session.gateway.read_account().observed_at)
        if kind == 'legacy':
            shared(session)
        elif kind == 'wallet':
            baseline['wallet'] += D(1)
        elif kind == 'identity':
            baseline['account_id'] = 'another-account'
        else:
            baseline['legacy_consumers_disabled'] = False
        executor = PortfolioExecutor(DemoPortfolioAdapter(session, capability=lambda *_: None),
            store, quote_currency='USDT', clock=session._now)
        with pytest.raises(SafetyBlocked):
            initialize(session, executor, **configuration(), reset_baseline=baseline)
        assert store.allocated_capital(session.adapter.account_id) == 0
        assert source(session, store) is None


@pytest.mark.parametrize('kind', ['amount','legacy','cash','unreconciled'])
def test_fresh_baseline_rejects_invalid_funding_without_postings(deployment, monkeypatch, kind):
    root, credentials, campaign, _ = deployment
    with closing(DemoRuntime(root)) as runtime, open_session(root, credentials, runtime,
            dict(GET=0,POST=0,DELETE=0), campaign=campaign) as (session,_), closing(PortfolioStore(root/'fresh.sqlite3')) as store:
        if kind != 'legacy':
            shared(session)
        session.gateway.recover(session.controller)
        config = configuration()
        if kind == 'amount':
            config['allocations'][0]['capital'] = D(11)
        if kind == 'cash':
            monkeypatch.setattr(session.adapter, 'read_facts', lambda: SimpleNamespace(usdt=lambda: dict(availableBalance=D(46))))
        if kind == 'unreconciled':
            account = session.gateway.read_account()
            monkeypatch.setattr(session.gateway, 'read_account', lambda: replace(account, reconciled=False))
        executor = PortfolioExecutor(DemoPortfolioAdapter(session, capability=lambda *_: None),
            store, quote_currency='USDT', clock=session._now)
        with pytest.raises(SafetyBlocked):
            initialize(session, executor, **config)
        assert store.allocated_capital(session.adapter.account_id) == 0
        assert source(session, store) is None
