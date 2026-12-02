import json
from pathlib import Path

import pytest

from factorlab.dataset.identity import file_hash, json_hash
from factorlab.strategies.research_handoff import research_evidence, build_research_package
from factorlab.strategies.package import install_package, demo_validation_candidate
from factorlab.strategies.loader import LoadedStrategy


ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def handoff(tmp_path):
    config = json.loads((ROOT / 'configs/research/p14_04_alpha_discovery.json').read_text())
    result = tmp_path / 'result.json'
    result.write_text('{"qualification":"NO_QUALIFIED_CANDIDATE"}')
    contract = dict(config=config, config_sha256=json_hash(config), code_commit='a' * 40,
        input_identity={'bars': 'b' * 64}, source_identity={'definition': 'c' * 64})
    audit = tmp_path / 'audit.json'
    audit.write_text(json.dumps({'negative_funding_sum_168': {'passed': True}}))
    receipts = {'account-summary': dict(path=str(result), sha256=file_hash(result)),
                'research-audit': dict(path=str(audit), sha256=file_hash(audit))}
    return contract, receipts


def test_frozen_research_evidence_preserves_negative_financial_outcome(handoff):
    contract, receipts = handoff
    evidence = research_evidence(contract, artifacts=receipts)
    assert evidence['research_code_commit'] == 'a' * 40
    assert evidence['configuration_sha256'] == contract['config_sha256']
    assert 'path' not in json.dumps(evidence)


def test_rejects_changed_configuration_and_artifacts(handoff):
    contract, receipts = handoff
    contract['config']['portfolio']['gross'] = .7
    with pytest.raises(ValueError, match='configuration'):
        research_evidence(contract, artifacts=receipts)
    contract['config_sha256'] = json_hash(contract['config'])
    Path(receipts['account-summary']['path']).write_text('changed')
    with pytest.raises(ValueError, match='artifact'):
        research_evidence(contract, artifacts=receipts)


@pytest.mark.parametrize('budget', [None, '1000'])
@pytest.mark.parametrize('qualified', [False, True])
def test_build_install_and_isolated_describe(handoff, tmp_path, budget, qualified):
    contract, receipts = handoff
    excluded = {'ICPUSDT', 'FTMUSDT', 'EOSUSDT', 'WAVESUSDT'} if qualified else set()
    if qualified:
        qualification = tmp_path / 'qualification.json'
        qualification.write_text(json.dumps([
            dict(symbol=symbol, status='UNAVAILABLE' if symbol in excluded else 'CONDITIONAL_EXECUTABLE')
            for symbol in contract['config']['data']['symbols']]))
        receipts['execution-qualification'] = dict(path=str(qualification), sha256=file_hash(qualification))
    arguments = dict(strategy_id='negative_funding_sum_168', strategy_version='1',
        account_id='paper-carry', contract=contract, artifacts=receipts, code_commit='d' * 40,
        execution_budget_usdt=budget)
    first = build_research_package(**arguments, destination=tmp_path / 'first.zip')
    second = build_research_package(**arguments, destination=tmp_path / 'second.zip')
    assert first['package_id'] == second['package_id']
    assert first['requirements']['execution']['shorting'] is True
    assert 'runtime.py' in first['files']
    for module in ('factorlab.factors.market', 'factorlab.compute.operators'):
        assert module in first['evidence']['runtime_sources']
        assert 'research_sources/' + module.replace('.', '/') + '.py' in first['files']
    installed, _ = install_package(tmp_path / 'first.zip', tmp_path / 'releases')
    strategy = LoadedStrategy.from_strategy_package(installed, trusted=True)
    try:
        assert strategy.spec.strategy_id == 'negative_funding_sum_168'
        assert strategy.spec.decision_kind == 'target_weights'
        assert set(strategy.spec.symbols) == set(contract['config']['data']['symbols']) - excluded
        assert strategy.spec.capital['requested'] == (10000 if budget is None else 1000)
        assert first['configuration']['research_config'] == contract['config']
        assert first['evidence']['configuration_sha256'] == json_hash(contract['config'])
        assert first['requirements']['capital']['requested'] == str(strategy.spec.capital['requested'])
        assert ('execution_budget_usdt' in first['configuration']) == (budget is not None)
    finally:
        strategy.close()


@pytest.mark.parametrize('demo_only', [False, True])
def test_demo_admission_preserves_experimental_evidence(handoff, tmp_path, demo_only):
    contract, receipts = handoff
    archive = tmp_path / 'carry.zip'
    manifest = build_research_package(strategy_id='negative_funding_sum_168',
        strategy_version='1', account_id='paper-carry', contract=contract,
        artifacts=receipts, code_commit='d' * 40, destination=archive,
        execution_budget_usdt='1000', demo_only=demo_only)
    binding = dict(market=manifest['market'], account_id='paper-carry',
        strategy_id=manifest['strategy_id'], instance_id='carry', allocation_id='carry-1000')
    assert manifest['evidence']['execution_authorization'] is False
    assert manifest['evidence']['qualification'] == 'EXPERIMENTAL_NOT_FINANCIALLY_QUALIFIED'
    if not demo_only:
        with pytest.raises(ValueError, match='Demo-only'):
            demo_validation_candidate(binding, manifest, expected_active=None, selection_id='carry-demo')
        return
    candidate = demo_validation_candidate(binding, manifest,
        expected_active=None, selection_id='carry-demo')
    assert candidate['evidence']['champion_promotion'] is False
    installed, _ = install_package(archive, tmp_path / 'releases')
    strategy = LoadedStrategy.from_strategy_package(installed, trusted=True, demo_validation=True)
    try:
        strategy.spec.require_binding(binding)
        assert strategy.spec.capital['requested'] == 1000
    finally:
        strategy.close()


def test_original_json_byte_receipt_is_not_a_canonical_json_hash(handoff, tmp_path):
    contract, receipts = handoff
    original = tmp_path / 'original.json'
    original.write_text(json.dumps(contract['config'], indent=2))
    contract['config_sha256'] = file_hash(original)
    with pytest.raises(ValueError, match='configuration'):
        research_evidence(contract, artifacts=receipts)
    receipts['research-config'] = dict(path=str(original), sha256=file_hash(original))
    evidence = research_evidence(contract, artifacts=receipts)
    assert evidence['frozen_configuration_sha256'] == file_hash(original)
    assert evidence['configuration_sha256'] == json_hash(contract['config'])


def test_rejects_missing_or_failed_account_audit(handoff):
    contract, receipts = handoff
    audit = receipts.pop('research-audit')
    with pytest.raises(ValueError, match='research-audit'):
        research_evidence(contract, artifacts=receipts)
    Path(audit['path']).write_text(json.dumps({'negative_funding_sum_168': {'passed': False}}))
    receipts['research-audit'] = dict(path=audit['path'], sha256=file_hash(audit['path']))
    with pytest.raises(ValueError, match='audit did not pass'):
        research_evidence(contract, artifacts=receipts)


def test_unsupported_strategy_is_not_implicitly_compiled(handoff, tmp_path):
    contract, receipts = handoff
    with pytest.raises(ValueError, match='unsupported'):
        build_research_package(strategy_id='arbitrary-runner', strategy_version='1',
            account_id='paper', contract=contract, artifacts=receipts, code_commit='d' * 40,
            destination=tmp_path / 'unsupported.zip')
