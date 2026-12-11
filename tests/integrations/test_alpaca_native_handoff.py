from dataclasses import asdict, replace
import pytest

from factorlab.integrations.alpaca.strategy_instances import StrategyInstances
from factorlab.strategies.package import build_package, install_package
from test_alpaca_instance_runtime import Account
from test_alpaca_instance_switch import request
from test_alpaca_portfolio import NOW


@pytest.mark.parametrize('interrupted', [False, True])
def test_flat_native_handoff_keeps_checkpoint_and_restarts_generic(tmp_path, interrupted, monkeypatch):
    binding = dict(market='ALPACA_US_EQUITY', account_id='paper', strategy_id='V69_CAUSAL',
                   instance_id='V69_CAUSAL', allocation_id='v69-original')
    configuration = dict(releases=str(tmp_path / 'releases'), trusted_python=True,
        instances=[dict(binding=binding, native_v69=True,
                        funding=dict(capital='50', initial_cash='50'))])
    account = Account()
    host = StrategyInstances(tmp_path, account, configuration, clock=lambda: NOW, revision='a' * 40)
    native = host.native['V69_CAUSAL']
    old_package = native.package_id
    prior_event = dict(protocol='FACTORLAB_DECISION_V2', binding=binding,
                       event_id='2026-11-16', event_time=NOW, data_type='closed_bar',
                       symbols={}, account={'account_id': 'paper', 'market': binding['market']},
                       allocation={'cash': 50, 'positions': {}}, context={})
    prior_decision = dict(kind='quantity_deltas', targets={},
                          state={'checkpoint': {'last_week': [2026, 47]}})
    prior_receipt = native.view.commit_decision(old_package, prior_event['event_id'],
        'synthetic-completed-input', prior_decision, event=prior_event,
        expected_checkpoint=native.view.checkpoint())
    native.view.acknowledge(prior_receipt)
    assert not native.view.outstanding(old_package)
    before = native.view.snapshot()
    assert before['checkpoint'] == prior_decision['state']
    assert before['watermark'] == prior_event['event_id']
    spec = replace(native.strategy.spec, version='synthetic-package-1')
    source = tmp_path / 'candidate-source'
    source.mkdir()
    (source / 'strategy.py').write_text(
        'from decimal import Decimal\n'
        'from factorlab.strategies.protocol import StrategySpecV2, DecisionV2\n'
        'class Strategy:\n'
        ' def describe(self): return StrategySpecV2(**' + repr(asdict(spec)) + ')\n'
        ' def decide(self, event, state): return DecisionV2("quantity_deltas", state=state)\n')
    fields = asdict(spec)
    requirements = {key: fields[key] for key in ('data', 'schedule', 'state', 'capital', 'execution')}
    requirements['capital']['requested'] = '0'
    archive = tmp_path / 'candidate.zip'
    build_package(source, dict(schema_version=2, interface='FACTORLAB_DECISION_V2',
        strategy_id=spec.strategy_id, strategy_version=spec.version, market=spec.market,
        account_id='paper', symbols=spec.symbols, execution_mode=spec.decision_kind,
        requirements=requirements, code_commit='b' * 40, entrypoint='strategy:Strategy',
        files={'strategy.py': ''}, configuration={}, dependencies=[], evidence={'fixture': 'synthetic'},
        migration='wait_flat'), archive)
    _, manifest = install_package(archive, tmp_path / 'releases')
    request(native.view, manifest, 'flat-handoff')
    old_state = dict(host.state['instances'])
    original_load = host.load
    def unavailable_package(version):
        raise OSError('synthetic candidate unavailable')
    host.load = unavailable_package
    with pytest.raises(OSError, match='candidate unavailable'):
        host._prepare_native_handoff('V69_CAUSAL', manifest['package_id'])
    assert not host.instances
    assert host.state['instances'] == old_state
    host.load = original_load
    from factorlab.integrations.alpaca.strategy_data import StrategyData, ReferenceUnavailable
    service = object()
    native.controller.adapter.market_service = service
    def unavailable_reference(data, candidate_service, candidate_spec):
        assert candidate_service is service
        assert candidate_spec.version == spec.version
        raise ReferenceUnavailable('synthetic unavailable reference')
    with monkeypatch.context() as patch:
        patch.setattr(StrategyData, 'qualify', unavailable_reference)
        with pytest.raises(ReferenceUnavailable, match='unavailable reference'):
            host._prepare_native_handoff('V69_CAUSAL', manifest['package_id'])
    assert native.view.snapshot()['active'] == old_package
    assert not host.instances
    assert host.state['instances'] == old_state
    if interrupted:
        def unavailable(version):
            raise OSError('synthetic activation interruption')
        native.activate_package = unavailable
    native.tick(None, {}, NOW, account.read_account_details())
    if interrupted:
        assert native.view.activation_callback()['reason'] == 'OSError'
        host.close()
        host = StrategyInstances(tmp_path, account, configuration, clock=lambda: NOW, revision='a' * 40)
        assert not host.native
        host.controllers['V69_CAUSAL'].step()
        assert host.views['V69_CAUSAL'].activation_callback() is None
        assert host.views['V69_CAUSAL'].snapshot()['checkpoint'] == before['checkpoint']
        assert host.views['V69_CAUSAL'].snapshot()['watermark'] == before['watermark']
        assert host.views['V69_CAUSAL'].decision(old_package, prior_event['event_id'],
            'synthetic-completed-input') == prior_receipt
        assert not host.views['V69_CAUSAL'].outstanding(old_package)
        assert host.store.cash('paper', 'V69_CAUSAL') == 50
        assert not account.posts
        host.close()
        return
    assert native.handed_off
    assert host.instances['V69_CAUSAL'].package_id == manifest['package_id']
    assert native.view.snapshot()['checkpoint'] == before['checkpoint']
    assert native.view.snapshot()['watermark'] == before['watermark']
    assert native.view.activation_callback() is None
    assert native.view.decision(old_package, prior_event['event_id'],
        'synthetic-completed-input') == prior_receipt
    assert not native.view.outstanding(old_package)
    assert host.store.cash('paper', 'V69_CAUSAL') == 50
    assert not account.posts
    old_manifest = native.view.manifest(old_package)
    install_package(tmp_path / ('native-v69-' + 'a' * 40 + '.zip'), tmp_path / 'releases')
    from factorlab.strategies.loader import StrategyPackageError
    with pytest.raises(StrategyPackageError, match='original native runtime'):
        host.load(old_package)
    request(native.view, old_manifest, 'reverse-native-wrapper')
    host.controllers['V69_CAUSAL'].step()
    assert native.view.snapshot()['active'] == manifest['package_id']
    assert native.view.snapshot()['checkpoint'] == before['checkpoint']
    assert native.view.snapshot()['watermark'] == before['watermark']
    assert native.view.decision(old_package, prior_event['event_id'],
        'synthetic-completed-input') == prior_receipt
    assert not native.view.outstanding(old_package)
    assert not account.posts
    host.close()
    host = StrategyInstances(tmp_path, account, configuration, clock=lambda: NOW, revision='a' * 40)
    assert not host.native
    assert host.instances['V69_CAUSAL'].package_id == manifest['package_id']
    assert host.views['V69_CAUSAL'].snapshot()['checkpoint'] == before['checkpoint']
    assert host.views['V69_CAUSAL'].snapshot()['watermark'] == before['watermark']
    assert host.views['V69_CAUSAL'].decision(old_package, prior_event['event_id'],
        'synthetic-completed-input') == prior_receipt
    assert not host.views['V69_CAUSAL'].outstanding(old_package)
    assert host.store.cash('paper', 'V69_CAUSAL') == 50
    assert not account.posts
    host.close()
