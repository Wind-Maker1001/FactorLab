import json
from hashlib import sha256

import pytest
import pandas as pd

from factorlab.research.prospective_carry import ACCOUNTS, audit_legacy_protocol


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf-8')
    return sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def legacy(tmp_path):
    protocol = tmp_path / 'protocol'
    identity = dump(protocol / 'prospective-contract.json', dict(
        frozen_utc='2026-11-30T17:00:00Z', config=dict(
            candidate_gate=dict(minimum_fresh_complete_days=120),
            inference=dict(hac_lags=20, bootstrap_block_days=20, bootstrap_repetitions=2000),
            capital_usdt=10000, shadow_account_id='p15-r01-funding-carry-shadow-v1',
            risk_and_cost=dict(gross_target_max=0.8, reserve_trigger=0.1,
                               reserve_restore=0.2, real_money=False),
            primary_family=dict(size=3, adjustment='HOLM', metrics=[
                'net_daily_return', 'daily_excess_over_dynamic_equal_weight',
                'daily_excess_over_dynamic_inverse_volatility']))))
    activation = dump(protocol / 'activation.json', dict(protocol_sha256=identity,
        activated_utc='2026-11-30T18:00:00Z', independent_start_utc='2026-12-01T00:00:00Z',
        data_root=str(tmp_path / 'data'), initial_cash_usdt=10000, initial_positions={},
        account_id='p15-r01-funding-carry-shadow-v1'))
    observation = protocol / 'observations' / '20261202T000000Z'
    dump(observation / 'observation.json', dict(activation_sha256=activation,
        previous_observation_sha256=None, start_utc='2026-12-01T00:00:00Z',
        end_exclusive_utc='2026-12-02T00:00:00Z', observed_utc='2026-12-02T00:19:00Z',
        input_vintages=[dict(version='missing', end_exclusive_utc='2026-12-02T00:00:00Z')],
        fresh_complete_days=1))
    dump(observation / 'independent-audits.json', {name: dict(passed=True) for name in ACCOUNTS})
    for name in ACCOUNTS:
        root = observation if name == ACCOUNTS[0] else observation / 'benchmarks' / name
        root.mkdir(parents=True, exist_ok=True)
        (root / 'daily.csv').write_text('timestamp,return\n2026-12-01T23:00:00Z,0.01\n')
    return protocol, observation


def test_legacy_count_does_not_certify_qualification(legacy):
    result = audit_legacy_protocol(*legacy)
    assert result['elapsed_days'] == 1
    assert result['calendar_days'] == result['corrected_calendar_slots'] == 1
    assert result['legacy_fresh_complete_days'] == 1
    assert result['qualified_days'] == 0
    assert result['accounting_passed']
    assert len(result['days'][0]['returns']) == 3
    assert 'DECISION_TIME_AVAILABILITY_NOT_EVIDENCED' in result['days'][0]['reasons']
    assert 'INPUT_VERSION_UNVERIFIED' in result['compatibility_issues']
    assert result['minimum_qualified_days'] == 120
    assert not result['automatic_deployment']


def test_missing_comparator_is_not_zero_filled(legacy):
    protocol, observation = legacy
    (observation / 'benchmarks' / ACCOUNTS[1] / 'daily.csv').unlink()
    result = audit_legacy_protocol(protocol)
    assert 'MISSING_OR_INVALID_DAILY_RETURN:' + ACCOUNTS[1] in result['days'][0]['reasons']
    assert ACCOUNTS[1] not in result['days'][0]['returns']


def test_broken_hash_and_missing_predecessor(legacy):
    protocol, observation = legacy
    path = observation / 'observation.json'
    receipt = json.loads(path.read_text())
    receipt.update(activation_sha256='wrong', previous_observation_sha256='missing')
    dump(path, receipt)
    result = audit_legacy_protocol(protocol)
    assert 'OBSERVATION_ACTIVATION_HASH_MISMATCH' in result['compatibility_issues']
    assert 'MISSING_PREVIOUS_OBSERVATION' in result['compatibility_issues']


def test_read_only_and_partial_day(legacy):
    protocol, observation = legacy
    path = observation / 'observation.json'
    receipt = json.loads(path.read_text())
    receipt['end_exclusive_utc'] = '2026-12-02T06:00:00Z'
    receipt['observed_utc'] = '2026-12-02T06:19:00Z'
    dump(path, receipt)
    before = {p: p.read_bytes() for p in protocol.rglob('*') if p.is_file()}
    result = audit_legacy_protocol(protocol)
    assert result['elapsed_days'] == 1.25
    assert result['calendar_days'] == 1
    assert before == {p: p.read_bytes() for p in protocol.rglob('*') if p.is_file()}


def test_zero_elapsed_has_no_calendar_slot(legacy):
    protocol, observation = legacy
    path = observation / 'observation.json'
    receipt = json.loads(path.read_text())
    receipt['end_exclusive_utc'] = receipt['start_utc']
    dump(path, receipt)
    result = audit_legacy_protocol(protocol)
    assert result['calendar_days'] == 0
    assert result['days'] == []


@pytest.mark.parametrize('section,key,value', [
    ('inference', 'bootstrap_block_days', 10),
    ('inference', 'hac_lags', 10),
    ('inference', 'bootstrap_repetitions', 100),
    ('candidate_gate', 'minimum_fresh_complete_days', 60),
    ('primary_family', 'metrics', ['wrong'] * 3),
    ('risk_and_cost', 'reserve_trigger', 0.5),
])
def test_changed_frozen_parameters_rejected(legacy, section, key, value):
    protocol, _ = legacy
    path = protocol / 'prospective-contract.json'
    contract = json.loads(path.read_text())
    contract['config'][section][key] = value
    dump(path, contract)
    assert 'UNSUPPORTED_FROZEN_GATE' in audit_legacy_protocol(protocol)['compatibility_issues']


def test_verified_hourly_and_decision_evidence_can_qualify(legacy):
    protocol, observation = legacy
    path = observation / 'observation.json'
    receipt = json.loads(path.read_text())
    payload = dict(partitions={})
    version = sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    payload['version_id'] = version
    dump(protocol.parent / 'data' / 'versions' / (version + '.json'), payload)
    receipt['input_vintages'][0]['version'] = version
    identity = dump(path, receipt)
    hours = pd.date_range('2026-12-01', periods=24, freq='h', tz='UTC')
    for name in ACCOUNTS:
        root = observation if name == ACCOUNTS[0] else observation / 'benchmarks' / name
        pd.DataFrame(dict(timestamp=hours, phase='open', cash=10000.,
                          unrealized=0., equity=10000.)).to_parquet(root / 'snapshots.parquet')
    acquisition = dict(version=version, available_utc='2026-11-30T23:00:00Z')
    digest = dump(observation / 'acquisition.json', acquisition)
    rows = [dict(execution_utc=hour.isoformat(), decision_utc=hour.isoformat(),
                 available_utc=acquisition['available_utc'], version=version,
                 input_receipt_path='acquisition.json', input_receipt_sha256=digest)
            for hour in hours]
    evidence = observation / 'decision-inputs.json'
    dump(evidence, dict(schema='FUNDING_CARRY_DECISION_INPUTS_V1',
                        observation_sha256=identity, hours=rows))
    result = audit_legacy_protocol(protocol, decision_inputs=evidence)
    assert result['days'][0]['reasons'] == []
    assert result['qualified_days'] == 1
    rows[0]['available_utc'] = '2026-12-02T00:00:00Z'
    dump(evidence, dict(schema='FUNDING_CARRY_DECISION_INPUTS_V1',
                        observation_sha256=identity, hours=rows))
    assert audit_legacy_protocol(protocol, decision_inputs=evidence)['qualified_days'] == 0
