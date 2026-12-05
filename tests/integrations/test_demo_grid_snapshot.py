"""Grid context account evidence through the offline signed HTTP adapter."""
from collections import Counter
from contextlib import closing
from datetime import timedelta
from decimal import Decimal as D
import json
from types import SimpleNamespace as NS

import pytest

from factorlab.errors import DataQualityError
from factorlab.integrations.binance.client import Response
from factorlab.integrations.binance_futures_trading import demo_grid_context as module
from factorlab.integrations.binance_futures_trading.demo_cli import open_session
from factorlab.integrations.binance_futures_trading.demo_instance_capability import DemoInstanceCapability
from factorlab.integrations.binance_futures_trading.demo_instance_owner import DemoInstanceOwner
from factorlab.integrations.binance_futures_trading.demo_runtime import DemoRuntime
from factorlab.integrations.binance_futures_trading.protocol import AccountReadExpired
from factorlab.trading.portfolio_execution import PortfolioStore
from test_binance_demo_network import NetworkFixture, wired
from test_binance_demo_strategy_session import deployment
from test_binance_dynamic_capital import position_margin


@pytest.mark.parametrize('scenario', [
    'fresh', 'stale_read', 'missing_positions', 'failed_read', 'missing_funding',
    'new_funding', 'order_mismatch', 'before_risk_expiry', 'during_risk_expiry',
    'source_expiry', 'monotonic_expiry',
])
def test_grid_snapshot_evidence(deployment, monkeypatch, position_margin, scenario):
    root, credentials, campaign, fake = deployment
    with closing(DemoRuntime(root)) as runtime:
        runtime.start_continuous(credentials.read_config(), opening_equity=D(1000),
                                 stop_epoch=runtime.stop_epoch())
        with (open_session(root, credentials, runtime, dict(GET=0, POST=0, DELETE=0),
                           campaign=campaign) as (session, _),
              closing(PortfolioStore(root / 'grid-snapshot.sqlite3')) as store):
            monkeypatch.setattr('factorlab.integrations.binance_futures_trading.network.datetime',
                                NS(now=lambda tz: session._now()))
            monkeypatch.setattr('factorlab.integrations.binance_futures_trading.demo_runtime.now', session._now)
            capability = DemoInstanceCapability(session, runtime, dispatch_gate=lambda binding: None)
            owner = DemoInstanceOwner.open(session, store, capability=capability)
            executor = owner.execution.executor
            account_id = session.adapter.account_id
            session.gateway.recover(session.controller)
            store.capital_policy.configure(account_id=account_id, currency='USDT', budget=D(27),
                fee_rate=D('.001'), mode='SHARED_SAME_DIRECTION')
            executor.allocate(account_id=account_id, strategy_id='one', allocation_id='one-funded',
                capital=D(7), initial_cash=D(7), official_equity=D(1000))
            store.capital_policy.bind(account_id=account_id, strategy_id='one',
                instance_id='one', allocation_id='one-funded')
            binding = dict(account_id=account_id, instance_id='one', allocation_id='one-funded')
            host = NS(session=session, owner=owner)
            decision = NS(store=NS(binding=lambda: binding), package_id='offline',
                          strategy=NS(spec=NS(symbols=())))
            monkeypatch.setattr(module, 'native_orders', lambda *args: {})
            state = dict(offset=0, reads=0, gateway=0, risk=0, guards=0)
            requests, acquired = Counter(), []
            original_network = NetworkFixture.__call__
            original_clock = session.adapter.clock
            original_monotonic = session.adapter.client.monotonic
            original_read = session.adapter.read_facts
            original_gateway = session.gateway.read_account
            original_risk = executor.capital_policy.risk_snapshot
            original_guard = session.adapter._require_fresh_account_read

            def network(self, request, timeout):
                requests[request.method + ' ' + request.path] += 1
                if scenario == 'stale_read':
                    state['offset'] = 6
                if scenario == 'failed_read' and request.path == '/fapi/v3/account':
                    raise DataQualityError('offline account failure')
                response = original_network(self, request, timeout)
                if scenario == 'missing_positions' and request.path == '/fapi/v3/account':
                    body = json.loads(response.body)
                    body['positions'] = None
                    return Response(response.status, response.headers, json.dumps(body).encode())
                return response

            def read(*, sync_funding=False):
                state['reads'] += 1
                assert sync_funding
                facts = original_read(sync_funding=sync_funding)
                acquired.append(facts)
                if scenario in ('before_risk_expiry', 'source_expiry', 'monotonic_expiry'):
                    state['offset'] = 6
                return facts

            def gateway(**kwargs):
                state['gateway'] += 1
                return original_gateway(**kwargs)

            def risk(*args, **kwargs):
                state['risk'] += 1
                assert kwargs['margin'] is acquired[0] is session.adapter.facts
                funds = acquired[0].usdt()
                assert kwargs['official_equity'] == funds['walletBalance'] + funds['unrealizedProfit']
                snapshot = original_risk(*args, **kwargs)
                if scenario == 'during_risk_expiry':
                    state['offset'] = 6
                return snapshot

            def guard(*args):
                if acquired:
                    state['guards'] += 1
                return original_guard(*args)

            monkeypatch.setattr(NetworkFixture, '__call__', network)
            monkeypatch.setattr(session.adapter, 'read_facts', read)
            monkeypatch.setattr(session.gateway, 'read_account', gateway)
            monkeypatch.setattr(executor.capital_policy, 'risk_snapshot', risk)
            monkeypatch.setattr(session.adapter, '_require_fresh_account_read', guard)
            monkeypatch.setattr(session.adapter, 'clock', lambda: original_clock() + timedelta(
                seconds=0 if scenario == 'monotonic_expiry' else state['offset']))
            monkeypatch.setattr(session.adapter.client, 'monotonic', lambda: original_monotonic() + (
                0 if scenario == 'source_expiry' else state['offset']))
            if scenario == 'missing_funding':
                monkeypatch.setattr(session.adapter, 'funding_coverage', lambda: None)
            elif scenario == 'new_funding':
                fake.funding_update('-.02', time_ms=int(session._now().timestamp() * 1000))
            elif scenario == 'order_mismatch':
                monkeypatch.setattr(session.adapter, 'order_consistency_index', lambda: {
                    'original-client-id': ('NEW', D(0), D(0), True, None)})

            if scenario in ('stale_read', 'before_risk_expiry', 'during_risk_expiry',
                            'source_expiry', 'monotonic_expiry'):
                with pytest.raises(AccountReadExpired) as raised:
                    module.grid_context(host, decision)
                assert isinstance(raised.value, DataQualityError)
                assert raised.value.category == 'STALE_ACCOUNT'
            elif scenario in ('failed_read', 'missing_positions'):
                with pytest.raises(DataQualityError):
                    module.grid_context(host, decision)
            else:
                result = module.grid_context(host, decision)
                if scenario == 'fresh':
                    assert result == dict(package_id='offline', grid_accounts={}, grid_rules={},
                                          grid_exits={}, execution=dict(native_to_client={}))
                else:
                    assert result is None

            assert state['reads'] == 1
            assert not any(key.startswith(('POST ', 'DELETE ')) for key in requests)
            if scenario in ('stale_read', 'failed_read', 'missing_positions'):
                assert session.adapter.facts is None
                assert state['risk'] == state['gateway'] == 0
            elif scenario in ('before_risk_expiry', 'source_expiry', 'monotonic_expiry'):
                assert state['risk'] == state['gateway'] == 0
                assert state['guards'] == 1
            else:
                assert state['risk'] == state['gateway'] == 1
                assert state['guards'] == 2
                assert requests['GET /fapi/v3/account'] == 1
                assert requests['GET /fapi/v1/openOrders'] == 1
                assert sum(requests.values()) == (8 if scenario == 'missing_funding' else 7)
            print(json.dumps(dict(scenario=scenario, requests=dict(requests), **state), sort_keys=True))


def test_expired_account_uses_existing_pause_and_recovery(monkeypatch):
    from factorlab.integrations.binance_futures_trading.demo_supervisor import DemoSupervisor

    events, reports = [], []
    feed = NS(status='RUNNING', reason=None, interval='1m', seconds=60,
              watermarks=lambda: (None, None))

    def pause(reason):
        events.append(('pause', reason))
        feed.status, feed.reason = 'PAUSED', reason

    def recover():
        events.append(('recover', None))
        feed.status, feed.reason = 'RUNNING', None

    def poll():
        events.append(('poll', None))
        if len(reports) == 0:
            raise AccountReadExpired('STALE_ACCOUNT: account read set exceeded five seconds')
        return dict(bars=0, quotes=1)

    feed.pause, feed.poll = pause, poll
    supervisor = DemoSupervisor(feed, before_poll=recover, report=lambda raw: reports.append(json.loads(raw)))
    waits = []

    def wait(delay):
        waits.append(delay)
        if len(reports) == 2:
            supervisor.stop()

    monkeypatch.setattr(supervisor.stopped, 'wait', wait)
    supervisor.run()
    assert events == [('recover', None), ('poll', None), ('pause', 'STALE_ACCOUNT'),
                      ('recover', None), ('poll', None), ('pause', 'STOPPED')]
    assert reports[0]['status'] == 'PAUSED' and reports[0]['quotes'] == 0
    assert reports[1]['status'] == 'RUNNING' and reports[1]['quotes'] == 1
    assert waits[0] == 2
