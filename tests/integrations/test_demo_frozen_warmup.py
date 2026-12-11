from contextlib import ExitStack, closing
from dataclasses import asdict
from datetime import timedelta
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import Mock
import sqlite3

import pytest

from test_binance_demo_network import wired

from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost
from factorlab.integrations.binance_futures_trading.demo_runtime import DemoRuntime
from factorlab.integrations.binance_futures_trading.protocol import SafetyBlocked
from factorlab.strategies.deployment import DeploymentStore, DeploymentController, OfflineAdapter
from factorlab.strategies.identity import content_identity
from factorlab.strategies.loader import LoadedStrategy
from factorlab.strategies.package import build_package, install_package
from factorlab.strategies.protocol import V2
from factorlab.trading import Market
from factorlab.trading.portfolio_execution import PortfolioStore
from factorlab.trading.realtime import identity
from factorlab.trading.storage import dumps
from test_binance_demo_execution import setup as demo_setup, NOW
from test_strategy_protocol_v2 import spec


@pytest.mark.parametrize('interruption', ['none', 'ack', 'progress', 'old-binding'])
def test_finite_existing_supplemental_normal_host_restart(tmp_path, monkeypatch, interruption, wired):
    adapter, gateway, controller, _ = demo_setup()
    declaration = spec('target_weights', market=Market.BINANCE_USDM.value,
        account_id=adapter.account_id, symbols=['NVDAUSDT'],
        capital=dict(currency='USDT', requested=D(7)),
        data=dict(data_types=['closed_bar', 'funding_settlement'], history_limit=1,
            historical_observations=True, warmup_bars=24, warmup_batch_bars=24),
        execution=dict(order_types=['LIMIT'], time_in_force=['GTC'], shorting=False,
            fractional_quantities=True, reduce_only=True))
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'strategy.py').write_text(
        'from decimal import Decimal\nfrom factorlab.strategies.protocol import StrategySpecV2, DecisionV2\n'
        'class Strategy:\n'
        ' def describe(self):\n  return StrategySpecV2(**' + repr(asdict(declaration)) + ')\n'
        ' def decide(self,event,state):\n  return DecisionV2("target_weights",targets={},state={"count":state.get("count",0)+1})\n'
        ' def migrate(self,state,from_version):\n  return state\n', encoding='utf-8')
    data = asdict(declaration)
    requirements = {key: data[key] for key in ('data', 'schedule', 'state', 'capital', 'execution')}
    requirements['capital'] = dict(requirements['capital'], requested='7')
    manifest = dict(schema_version=2, interface=V2, strategy_id=declaration.strategy_id,
        strategy_version='2', market=declaration.market, account_id=declaration.account_id,
        symbols=declaration.symbols, execution_mode='target_weights', requirements=requirements,
        code_commit='a'*40, entrypoint='strategy:Strategy', files={'strategy.py': ''}, configuration={},
        dependencies=[], evidence={'fixture': 'bounded-history'}, migration='wait_flat')
    archive = tmp_path / 'strategy.zip'
    manifest = build_package(source, manifest, archive)
    release, _ = install_package(archive, tmp_path / 'strategy-releases')
    package = manifest['package_id']
    binding = dict(market=declaration.market, account_id=adapter.account_id, instance_id='one',
        allocation_id='original-allocation', strategy_id=declaration.strategy_id)
    try:
        with ExitStack() as outer:
            capital = outer.enter_context(closing(PortfolioStore(tmp_path / 'portfolio.sqlite3')))
            capital.db.execute('INSERT INTO portfolio_allocations VALUES(?,?,?,?,?)',
                (adapter.account_id, 'one', 'original-allocation', '7', '7'))
            capital.capital_policy.configure(account_id=adapter.account_id, currency='USDT', budget=D(27), fee_rate=D(0))
            registry = outer.enter_context(closing(DeploymentStore(tmp_path / 'strategy-deployment.sqlite3')))
            registry.register_instance(binding)
            view = outer.enter_context(closing(registry.for_instance('one')))
            view.request(manifest, dict(schema='FACTORLAB_CHAMPION_PROMOTION_V2', binding=binding,
                selection_id='selection', decision='PROMOTE', qualified=True, strictly_better=True,
                expected_active=None, package_id=package, evidence=manifest['evidence']))
            loaded = LoadedStrategy.from_strategy_package(release, trusted=True)
            DeploymentController(view, OfflineAdapter(), load_strategy=lambda version: loaded).step()
            runtime = outer.enter_context(closing(DemoRuntime(tmp_path)))
            base = dict(protocol=V2, binding=binding, event_id='warmup:batch', event_time=NOW,
                data_type='closed_bar', historical=True, symbols={}, account={}, allocation={})
            observation = dict(observed_at=NOW-timedelta(hours=24)+timedelta(seconds=31),
                effective_at=NOW-timedelta(hours=24)+timedelta(seconds=30),
                source='OFFICIAL_DEMO', payload={'symbol': 'NVDAUSDT', 'rate': D('0.01')})
            receipt = None
            for turn in range(2):
                session = SimpleNamespace(adapter=adapter, gateway=gateway, controller=controller,
                    _now=lambda: NOW, instance_owner=None, status=lambda: {},
                    symbol_context=lambda symbol: SimpleNamespace(rules=gateway.rules))
                with ExitStack() as stack:
                    if interruption == 'old-binding':
                        original = dict(loaded.binding, runtime_sha256='0' * 64)
                        view.bind_runtime(package, original)
                        with pytest.raises(ValueError, match='instance runtime identity changed'):
                            DemoInstanceHost(session, runtime, registry, tmp_path / 'strategy-releases',
                                tmp_path, stack, SimpleNamespace(desired=lambda: 'RUNNING'), existing_instance='one')
                        assert view._runtime_binding(package)['binding'] == dumps(original)
                        assert view.checkpoint() == {}
                        return
                    host = DemoInstanceHost(session, runtime, registry, tmp_path / 'strategy-releases',
                        tmp_path, stack, SimpleNamespace(desired=lambda: 'RUNNING'), existing_instance='one')
                    for name in ('collect_funding', 'collect_bars', 'collect_order_events'):
                        monkeypatch.setattr(host, name, Mock(side_effect=AssertionError('collection forbidden')))
                    monkeypatch.setattr(host.owner.execution, 'execute', Mock(side_effect=AssertionError('dispatch forbidden')))
                    db = controller.store.db
                    if turn == 0:
                        db.execute('INSERT INTO demo_strategy_observations VALUES(?,?,?,?,?)',
                            ('observation', 'NVDAUSDT', 'funding_settlement', observation['observed_at'].isoformat(),
                             dumps(observation)))
                        position = db.execute('SELECT max(rowid) FROM demo_strategy_observations').fetchone()[0]
                        event_id = base['event_id'] + ':supplemental:' + identity(('NVDAUSDT', 'funding_settlement', position))
                        chunk = dict(base, event_id=event_id, data_type='funding_settlement',
                            symbols={'NVDAUSDT': dict(watermark=event_id, history={'funding_settlement': [observation]},
                                observations={'funding_settlement': observation})})
                        frozen = dumps(chunk)
                        db.execute('INSERT INTO demo_instance_inputs VALUES(?,?,?,?)', ('one', package, event_id, frozen))
                        db.execute('INSERT INTO demo_history_warmup VALUES(?,?,?,?,?)',
                            ('one', package, (NOW-timedelta(hours=24)).isoformat(), NOW.isoformat(), (NOW-timedelta(hours=24)).isoformat()))
                        db.execute('INSERT INTO demo_history_warmup_batches VALUES(?,?,?,?,?,?,?)',
                            ('one', package, base['event_id'], dumps(base), position, 0, 0))
                        with pytest.raises(SafetyBlocked, match='identity mismatch'):
                            host.warmup.resume_existing('one', package, event_id, 'wrong')
                        with pytest.raises(SafetyBlocked, match='package is not active'):
                            host.warmup.resume_existing('one', 'other-package', event_id, content_identity(chunk))
                        for desired in ('PAUSED', 'STOPPED'):
                            host.control.desired = lambda desired=desired: desired
                            with pytest.raises(SafetyBlocked, match='not running'):
                                host.warmup.resume_existing('one', package, event_id, content_identity(chunk))
                        host.control.desired = lambda: 'RUNNING'
                        different = dict(chunk, event_id=event_id + '-other')
                        db.execute('INSERT INTO demo_instance_inputs VALUES(?,?,?,?)',
                            ('one', package, different['event_id'], dumps(different)))
                        with pytest.raises(SafetyBlocked, match='next supplemental input differs'):
                            host.warmup.resume_existing('one', package, different['event_id'], content_identity(different))
                        db.execute('DELETE FROM demo_instance_inputs WHERE event_id=?', (different['event_id'],))
                        assert view.checkpoint() == {}
                        if interruption == 'ack':
                            active = host.owner.instances['one'][0]
                            monkeypatch.setattr(active.store, 'acknowledge', Mock(side_effect=OSError('ack interrupted')))
                        if interruption == 'progress':
                            def fail_update(action, first, second, *_):
                                return sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_UPDATE and first == 'demo_history_warmup_batches' else sqlite3.SQLITE_OK
                            db.set_authorizer(fail_update)
                    try:
                        current = host.warmup.resume_existing('one', package, event_id, content_identity(chunk))
                    except (OSError, sqlite3.DatabaseError):
                        assert turn == 0 and interruption != 'none'
                    else:
                        if receipt is not None:
                            assert current == receipt
                        receipt = current
                    finally:
                        db.set_authorizer(None)
                    host.owner.execution.execute.assert_not_called()
                    assert db.execute('SELECT payload FROM demo_instance_inputs').fetchall() == [(frozen,)]
            assert view.checkpoint() == {'count': 1}
            assert view.outstanding(package) == []
            assert receipt['decision']['targets'] == {}
            assert controller.store.db.execute('SELECT stream_index,after_rowid FROM demo_history_warmup_batches').fetchone() == (0, position)
            assert controller.store.db.execute('SELECT count(*) FROM demo_instance_outbox').fetchone()[0] == 0
            from factorlab.integrations.binance_futures_trading.demo_cli import parse_args, run_command
            from factorlab.integrations.binance_futures_trading.demo_runtime import bind_account, journal_id, operator_lock
            from factorlab.integrations.binance_futures_trading.demo_session import observe_demo_account, demo_account_configuration
            from factorlab.integrations.binance_futures_trading.demo_strategy_supervisor import StrategyControl
            from factorlab.integrations.binance_futures_trading.protocol import Credentials, Environment
            from test_binance_demo_runtime import MemoryCredentialStore
            credentials = MemoryCredentialStore()
            credential = Credentials('demo-key', 'demo-secret', Environment.DEMO)
            facts, _ = observe_demo_account(credential)
            bind_account(credentials, credential, facts, demo_account_configuration(facts))
            journal = tmp_path / journal_id(adapter.account_id)
            journal.mkdir()
            for original, name in [(controller.store.db, 'controller.sqlite3'), (adapter.store.db, 'protocol.sqlite3')]:
                with closing(sqlite3.connect(journal / name)) as target:
                    original.backup(target)
            with closing(StrategyControl(tmp_path / 'grid-supervisor.sqlite3', {})):
                pass
            args = parse_args(['resume-frozen-warmup', '--instance', 'one', '--package', package,
                '--event', event_id, '--input-identity', content_identity(chunk)])
            counts = dict(GET=0, POST=0, DELETE=0)
            with operator_lock(tmp_path):
                result = run_command(args, tmp_path, credentials, runtime, counts, '')
            assert result['status'] == 'DEMO_FROZEN_WARMUP_COMMITTED'
            assert result['receipt'] == receipt
            assert counts['GET'] > 0 and counts['POST'] == counts['DELETE'] == 0
    finally:
        controller.store.close()
        adapter.store.close()
