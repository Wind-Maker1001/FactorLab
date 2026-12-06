"""Read-only qualification of legacy FundingCarry observation evidence.

Acquisition receipts establish knowledge time, not historical availability.
Legacy replay output alone cannot certify an executable prospective day.
"""
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.research.data_versions import DataVersionStore


ACCOUNTS = ('negative_funding_sum_168', 'DYNAMIC_EQUAL_WEIGHT',
            'DYNAMIC_INVERSE_VOLATILITY')


def _read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _hash(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def audit_legacy_protocol(protocol, observation=None, *, data_root=None,
                          decision_inputs=None):
    """Return correction evidence without writing or replaying frozen artifacts.

    ``observation`` is an observation directory; by default use the latest
    receipt. Qualified days require independently evidenced decision-time
    availability; retrospective acquisition never supplies that evidence.
    Missing evidence is returned as a reason, not imputed as a valid day.

    ``decision_inputs`` optionally names a JSON receipt with schema
    FUNDING_CARRY_DECISION_INPUTS_V1, observation_sha256 and an ``hours`` list.
    Each hour binds execution_utc, decision_utc, available_utc, version and
    input_receipt_path/input_receipt_sha256. The referenced acquisition receipt
    must bind the same version and available_utc. Hashes establish consistency,
    not authenticity; these receipts must come from the trusted acquisition
    process, never a retrospective declaration of historical availability.
    """
    protocol = Path(protocol)
    contract_path = protocol / 'prospective-contract.json'
    activation_path = protocol / 'activation.json'
    contract, activation = _read(contract_path), _read(activation_path)
    config = contract['config']
    paths = list((protocol / 'observations').glob('*/observation.json'))
    if observation is None:
        observation = max(paths, key=lambda p: pd.Timestamp(_read(p)['end_exclusive_utc'])).parent
    observation = Path(observation)
    selected = observation / 'observation.json'
    receipt = _read(selected)
    by_hash = {_hash(p): p for p in [*paths, selected]}
    issues, chain = [], []
    if activation['protocol_sha256'] != _hash(contract_path):
        issues.append('ACTIVATION_CONTRACT_HASH_MISMATCH')
    cursor, seen = selected, set()
    while cursor is not None:
        digest = _hash(cursor)
        if digest in seen:
            issues.append('OBSERVATION_CHAIN_CYCLE')
            break
        seen.add(digest)
        item = _read(cursor)
        chain.append(item)
        if item['activation_sha256'] != _hash(activation_path):
            issues.append('OBSERVATION_ACTIVATION_HASH_MISMATCH')
        predecessor = item['previous_observation_sha256']
        if predecessor is None:
            break
        cursor = by_hash.get(predecessor)
        if cursor is None:
            issues.append('MISSING_PREVIOUS_OBSERVATION')
    chain.reverse()
    start = pd.Timestamp(activation['independent_start_utc'])
    end = pd.Timestamp(receipt['end_exclusive_utc'])
    for index, item in enumerate(chain):
        if pd.Timestamp(item['start_utc']) != start:
            issues.append('OBSERVATION_START_CHANGED')
        if pd.Timestamp(item['observed_utc']) < pd.Timestamp(item['end_exclusive_utc']):
            issues.append('OBSERVATION_PRECEDES_COMPLETED_INPUT')
        if index:
            previous = chain[index - 1]
            if (pd.Timestamp(item['end_exclusive_utc']) <= pd.Timestamp(previous['end_exclusive_utc'])
                    or item['input_vintages'][:-1] != previous['input_vintages']):
                issues.append('INPUT_VINTAGE_CHAIN_CHANGED')
    if (pd.Timestamp(contract['frozen_utc']) > pd.Timestamp(activation['activated_utc'])
            or pd.Timestamp(activation['activated_utc']) >= start):
        issues.append('INVALID_ACTIVATION_ORDER')
    if (config['candidate_gate']['minimum_fresh_complete_days'] != 120
            or config['inference']['hac_lags'] != 20
            or config['inference']['bootstrap_repetitions'] != 2000
            or config['inference'].get('bootstrap_block_days') != 20
            or config['primary_family'].get('metrics') != [
                'net_daily_return', 'daily_excess_over_dynamic_equal_weight',
                'daily_excess_over_dynamic_inverse_volatility']
            or config.get('capital_usdt') != 10000
            or activation.get('initial_cash_usdt') != 10000
            or activation.get('initial_positions') != {}
            or activation.get('account_id') != config.get('shadow_account_id')
            or config.get('shadow_account_id') != 'p15-r01-funding-carry-shadow-v1'
            or config.get('risk_and_cost', {}).get('gross_target_max') != 0.8
            or config.get('risk_and_cost', {}).get('reserve_trigger') != 0.1
            or config.get('risk_and_cost', {}).get('reserve_restore') != 0.2
            or config.get('risk_and_cost', {}).get('real_money') is not False
            or config['primary_family']['size'] != 3
            or config['primary_family']['adjustment'] != 'HOLM'):
        issues.append('UNSUPPORTED_FROZEN_GATE')
    store = DataVersionStore(Path(data_root or activation['data_root']))
    versions = []
    for vintage in receipt['input_vintages']:
        try:
            manifest = store.manifest(vintage['version'])
            if manifest['version_id'] != vintage['version']:
                issues.append('INPUT_VERSION_ID_MISMATCH')
            versions.append(dict(version=vintage['version'], status='MANIFEST_VERIFIED',
                                 end_exclusive_utc=vintage['end_exclusive_utc']))
        except (FileNotFoundError, ValueError) as error:
            issues.append('INPUT_VERSION_UNVERIFIED')
            versions.append(dict(version=vintage['version'], status='UNVERIFIED', error=str(error)))
    audit_path = observation / 'independent-audits.json'
    audits = _read(audit_path) if audit_path.exists() else {}
    account_ok = all(audits.get(name, {}).get('passed') is True for name in ACCOUNTS)
    if not account_ok:
        issues.append('ACCOUNT_AUDIT_MISSING_OR_FAILED')
    returns = {}
    for name in ACCOUNTS:
        root = observation if name == ACCOUNTS[0] else observation / 'benchmarks' / name
        path = root / 'daily.csv'
        if path.exists():
            daily = pd.read_csv(path, index_col=0)
            daily.index = pd.to_datetime(daily.index, utc=True).normalize()
            returns[name] = daily['return']
    hourly = {}
    for name in ACCOUNTS:
        root = observation if name == ACCOUNTS[0] else observation / 'benchmarks' / name
        path = root / 'snapshots.parquet'
        if path.exists():
            frame = pd.read_parquet(path)
            if {'timestamp', 'phase', 'equity', 'cash', 'unrealized'}.issubset(frame.columns):
                frame['timestamp'] = pd.to_datetime(frame.timestamp, utc=True)
                hourly[name] = frame.loc[frame.phase == 'open'].set_index('timestamp')
    evidence = {}
    evidence_errors = []
    if decision_inputs is not None:
        decision_inputs = Path(decision_inputs)
        inputs = _read(decision_inputs)
        if (inputs.get('schema') != 'FUNDING_CARRY_DECISION_INPUTS_V1'
                or inputs.get('observation_sha256') != _hash(selected)):
            evidence_errors.append('DECISION_INPUT_RECEIPT_BINDING_INVALID')
        else:
            for row in inputs['hours']:
                stamp = pd.Timestamp(row['execution_utc'])
                if stamp in evidence:
                    evidence_errors.append('DUPLICATE_DECISION_INPUT_HOUR')
                evidence[stamp] = row
    calendar = (pd.date_range(start.normalize(), end.normalize(), freq='D', inclusive='left')
                if end.normalize() > start.normalize() else pd.DatetimeIndex([], tz='UTC'))
    days = []
    for day in calendar:
        reasons = list(dict.fromkeys(issues))
        if day < start:
            reasons.append('PARTIAL_START_DAY')
        values = {}
        for name in ACCOUNTS:
            series = returns.get(name)
            rows = None if series is None else series.loc[series.index == day]
            if rows is None or len(rows) != 1 or not np.isfinite(rows.iloc[0]):
                reasons.append('MISSING_OR_INVALID_DAILY_RETURN:' + name)
            else:
                values[name] = float(rows.iloc[0])
        reasons.extend(evidence_errors)
        hours = pd.date_range(day, periods=24, freq='h')
        hourly_evidence = {}
        for name in ACCOUNTS:
            frame = hourly.get(name)
            marks = None if frame is None else frame.loc[frame.index.isin(hours)]
            hourly_evidence[name] = dict(expected_slots=24,
                observed_slots=0 if marks is None else len(marks.index.unique()),
                missing_slots=[h.isoformat() for h in hours
                               if marks is None or h not in marks.index])
            if (marks is None or len(marks) != 24 or not marks.index.is_unique
                    or not hours.isin(marks.index).all()):
                reasons.append('INCOMPLETE_HOURLY_ACCOUNT_MARKS:' + name)
            elif (not np.isfinite(marks[['equity', 'cash', 'unrealized']].to_numpy()).all()
                    or not np.allclose(marks.equity, marks.cash + marks.unrealized,
                                       atol=1e-6, rtol=0)):
                reasons.append('INVALID_HOURLY_ACCOUNT_NAV:' + name)
        for hour in hours:
            row = evidence.get(hour)
            vintage = next((v for v in receipt['input_vintages']
                            if hour < pd.Timestamp(v['end_exclusive_utc'])), None)
            if row is None:
                reasons.append('DECISION_TIME_AVAILABILITY_NOT_EVIDENCED')
                owner = next((r for r in chain if vintage in r['input_vintages']), None)
                if owner is not None and pd.Timestamp(owner['observed_utc']) > hour:
                    reasons.append('VINTAGE_FIRST_OBSERVED_AFTER_EXECUTION')
                continue
            decision = pd.Timestamp(row['decision_utc'])
            available = pd.Timestamp(row['available_utc'])
            if (decision > hour or available > decision or vintage is None
                    or row['version'] != vintage['version']):
                reasons.append('LATE_OR_WRONG_DECISION_INPUT')
                continue
            acquisition = decision_inputs.parent / row['input_receipt_path']
            if not acquisition.is_file():
                reasons.append('ACQUISITION_RECEIPT_MISSING')
                continue
            source = _read(acquisition)
            if (_hash(acquisition) != row['input_receipt_sha256']
                    or source.get('version') != row['version']
                    or pd.Timestamp(source['available_utc']) != available):
                reasons.append('ACQUISITION_RECEIPT_INVALID')
        days.append(dict(day_utc=day.isoformat(), qualified=not reasons,
                         reasons=list(dict.fromkeys(reasons)), returns=values,
                         hourly_account_evidence=hourly_evidence))
    return dict(schema='FUNDING_CARRY_LEGACY_COMPATIBILITY_V1',
        independent_start_utc=start.isoformat(), end_exclusive_utc=end.isoformat(),
        elapsed_days=float((end-start)/pd.Timedelta(days=1)),
        calendar_days=len(calendar), qualified_days=sum(d['qualified'] for d in days),
        legacy_fresh_complete_days=receipt['fresh_complete_days'],
        corrected_calendar_slots=len(calendar), days=days,
        compatibility_issues=list(dict.fromkeys(issues)), input_versions=versions,
        observation_chain_length=len(chain), accounting_passed=account_ok,
        accounting_evidence='LEGACY_INDEPENDENT_AUDIT_RECEIPTS_NOT_NEW_RECONSTRUCTION',
        frozen_inference=config['inference'], primary_family=config['primary_family'],
        minimum_qualified_days=120, primary_gate_evaluated=False,
        financial_status='INSUFFICIENT_QUALIFIED_PROSPECTIVE_EVIDENCE',
        automatic_deployment=False)
