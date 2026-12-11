"""Decision deadlines at the real Demo HTTP dispatch boundary."""
from contextlib import closing
from datetime import timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from test_binance_demo_network import NetworkFixture, wired
from test_binance_demo_strategy_session import deployment
from test_binance_dynamic_capital import position_margin
from test_binance_demo_execution import intent
from factorlab.integrations.binance_futures_trading.demo_cli import open_session
from factorlab.integrations.binance_futures_trading.demo_runtime import DemoRuntime
from factorlab.integrations.binance_futures_trading.demo_instance_capability import DemoInstanceCapability
from factorlab.integrations.binance_futures_trading.demo_instance_owner import DemoInstanceOwner
from factorlab.trading.portfolio_execution import PortfolioStore, ExecutionQuote, InstrumentRules
from factorlab.trading import OrderStatus


@pytest.mark.parametrize('scenario', ['before', 'exact', 'after', 'second', 'freeze', 'retire'])
def test_final_mark_get_cannot_carry_order_past_deadline(deployment, position_margin, monkeypatch, scenario):
    root, credentials, campaign, fake = deployment
    original_http = NetworkFixture.__call__
    with closing(DemoRuntime(root)) as runtime:
        runtime.start_continuous(credentials.read_config(), opening_equity=D(1000),
                                 stop_epoch=runtime.stop_epoch())
        with open_session(root, credentials, runtime, dict(GET=0, POST=0, DELETE=0),
                          campaign=campaign) as (session, _), closing(PortfolioStore(root / 'deadline.sqlite3')) as store:
            clock = [session._now()]
            session._now = lambda: clock[0]
            session.gateway.clock = session._now
            monkeypatch.setattr('factorlab.integrations.binance_futures_trading.network.datetime',
                               SimpleNamespace(now=lambda tz: clock[0]))
            monkeypatch.setattr('factorlab.integrations.binance_futures_trading.demo_runtime.now', session._now)
            capability = DemoInstanceCapability(session, runtime, dispatch_gate=lambda binding: None)
            owner = DemoInstanceOwner.open(session, store, capability=capability)
            executor = owner.execution.executor
            account = session.adapter.account_id
            session.gateway.recover(session.controller)
            store.capital_policy.configure(account_id=account, currency='USDT', budget=D(27),
                fee_rate=D('.001'), mode='SHARED_SAME_DIRECTION')
            executor.allocate(account_id=account, strategy_id='one', allocation_id='funded',
                capital=D(7), initial_cash=D(7), official_equity=D(1000))
            store.capital_policy.bind(account_id=account, strategy_id='one',
                                     instance_id='one', allocation_id='funded')
            session.controller.store.record_metadata('demo:instance:one', dict(
                binding=dict(account_id=account, instance_id='one', allocation_id='funded'),
                symbols=['NVDAUSDT'], allocation=dict(budget_usdt=D(7))))
            children = [intent('di-final-' + str(i), limit='100', quantity='.01')
                        for i in range(2 if scenario == 'second' else 1)]
            for child in children:
                owner.execution.owners.claim(child, instance_id='one', allocation_id='funded')
            at = clock[0]
            deadline = at + timedelta(seconds=1)
            plan_id = executor.create(account_id=account, strategy_id='one', strategy_version='1',
                trading_session='demo', weights={}, owned_symbols=['NVDAUSDT'], now=at,
                direct_orders=[(child, D(100)) for child in children], submission_deadline=deadline)
            marks = []
            admitted = []
            submit = executor.adapter.submit_risk_checked
            def record_admission(child, admit):
                def record(facts):
                    result = admit(facts)
                    admitted.append((child.client_order_id, clock[0]))
                    return result
                return submit(child, record)
            monkeypatch.setattr(executor.adapter, 'submit_risk_checked', record_admission)
            def http(self, request, timeout):
                result = original_http(self, request, timeout)
                if scenario == 'second' and request.method == 'POST':
                    import json
                    from factorlab.integrations.binance.client import Response
                    payload = json.loads(result.body)
                    self.trade_update(payload['clientOrderId'], quantity='.01')
                    result = Response(result.status, result.headers,
                                      json.dumps(self.orders[payload['clientOrderId']]).encode())
                if request.path == '/fapi/v1/premiumIndex':
                    marks.append(request)
                    assert admitted and admitted[-1][1] < deadline
                    if scenario == 'freeze':
                        plan = store.plan(plan_id)
                        plan['stop_reason'] = 'STOPPED'
                        store.save_plan(plan)
                    elif scenario in {'exact', 'after'} or scenario == 'second' and len(marks) == 2:
                        clock[0] = deadline + (timedelta(microseconds=1) if scenario == 'after' else timedelta(0))
                return result
            monkeypatch.setattr(NetworkFixture, '__call__', http)
            if scenario == 'retire':
                assert executor.retire_unsubmitted(plan_id, reason='OPERATOR').phase == 'COMPLETE'
            quotes = {'NVDAUSDT': ExecutionQuote('NVDAUSDT', D(100), D(100), at, at, 'demo', 'HTTP_STUB')}
            rules = {'NVDAUSDT': InstrumentRules(D('.01'), D(1), price_tick=D('.01'))}
            executor.run_once(plan_id, equity=D(1000), quotes=quotes, rules=rules, now=at)
            posted = [c for c in children if c.client_order_id in fake.orders]
            assert len(posted) == (1 if scenario in {'before', 'second'} else 0)
            assert len(marks) == (0 if scenario == 'retire' else len(children)), store.plan(plan_id)['reasons']
            for child in children[len(posted):] if scenario != 'retire' else []:
                saved = store.portfolio_order(child.client_order_id, plan_id=plan_id)
                assert not saved['attempted'] and not saved['uncertain']
                assert child.client_order_id not in session._protocol_ids()
                assert child.client_order_id not in session.gateway.state.orders
            assert len(session.gateway.state.submissions) == len(posted)
            assert runtime.db.execute("SELECT count(*) FROM dispatches WHERE method='POST'").fetchone()[0] == len(posted)
            assert runtime.db.execute('SELECT count(*) FROM exit_budget_reservations').fetchone()[0] == len(posted)
            if scenario in {'exact', 'after', 'second'}:
                executor.run_once(plan_id, equity=D(1000), quotes=quotes, rules=rules, now=at)
                assert len([c for c in children if c.client_order_id in fake.orders]) == len(posted)
            if scenario != 'retire':
                monkeypatch.setattr(NetworkFixture, '__call__', original_http)
                clock[0] = deadline
                assert executor.expire(plan_id).phase == 'COMPLETE'
                owner.reconcile()
                assert all(o['record'].snapshot.status in {OrderStatus.CANCELED, OrderStatus.FILLED}
                           for o in store.orders(plan_id))
            assert sum(method == 'POST' for method, *_ in fake.calls) == len(posted)
            assert sum(method == 'DELETE' for method, *_ in fake.calls) == (1 if scenario == 'before' else 0)
