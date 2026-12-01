import json
from pathlib import Path

import pytest

from factorlab.dataset.identity import file_hash, json_hash
from factorlab.strategies.research_handoff import research_evidence, build_research_package
from factorlab.strategies.package import install_package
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


def test_build_install_and_isolated_describe(handoff, tmp_path):
    contract, receipts = handoff
    arguments = dict(strategy_id='negative_funding_sum_168', strategy_version='1',
        account_id='paper-carry', contract=contract, artifacts=receipts, code_commit='d' * 40)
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
        assert strategy.spec.capital['requested'] == 10000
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
