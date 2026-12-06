"""Credit runner registration, temporal evidence gates and consumer dispatch."""
import json

import pandas as pd
import pytest

from factorlab.experiments.credit_risk import admission_bytes, run_credit_risk, validate_inputs


def definition(method='audit', **updates):
    result = dict(schema_version=1, method=method, qualification='CONTROLLED',
                  as_of='2024-01-01T00:00:00Z', target_event='company_default',
                  horizon_days=30, label_definition='first company default in 30 days',
                  cohort_id='controlled-issuer-cohort', data_version='v1', options={})
    result.update(updates)
    return result


def inputs_at(tmp_path, spec, data, events=None):
    path = tmp_path / 'definition.json'
    path.write_text(json.dumps(spec), encoding='utf-8')
    data.to_csv(tmp_path / 'data.csv', index=False)
    inputs = dict(definition=path, data=tmp_path / 'data.csv')
    if events is not None:
        events.to_csv(tmp_path / 'events.csv', index=False)
        inputs['events'] = tmp_path / 'events.csv'
    return inputs


def cohort_tables():
    rows, events = [], []
    for role, anchor in enumerate(['2020-01-01', '2021-01-01', '2022-01-01']):
        for i in range(4):
            issuer = f'{role}-{i}'
            rows.append(dict(issuer_id=issuer, observation_at=anchor + 'T00:00:00Z',
                x=float(i), eligibility_start='2019-01-01T00:00:00Z',
                eligibility_end='2025-01-01T00:00:00Z', eligibility_known_at='2018-01-01T00:00:00Z',
                eligibility_source='controlled registry', features_available_at='2019-01-01T00:00:00Z',
                feature_source='controlled prior filing', followup_start='2019-01-01T00:00:00Z',
                followup_end='2023-01-01T00:00:00Z', followup_known_at='2023-01-02T00:00:00Z',
                followup_source='controlled exhaustive register', coverage_event_types='["company_default"]'))
            if i % 2:
                events.append(dict(issuer_id=issuer, event_id=issuer, event_group_id=issuer,
                    event_type='company_default', occurred_at=anchor[:8] + '10T00:00:00Z',
                    public_at=anchor[:8] + '11T00:00:00Z', source='controlled event register'))
    # Ascertainment must be known before each temporal role ends.
    for row in rows:
        row['followup_known_at'] = row['observation_at'][:4] + '-02-01T00:00:00Z'
    return pd.DataFrame(rows), pd.DataFrame(events)


def pd_definition(**updates):
    spec = definition('pd', features=['x'], model='logistic',
        split=dict(train_end='2020-06-01T00:00:00Z', calibration_end='2021-06-01T00:00:00Z',
                   test_end='2022-06-01T00:00:00Z', evaluation_as_of='2023-01-01T00:00:00Z'),
        sample_requirements={f'min_{role}_{kind}': 1 for role in ('train', 'calibration', 'test')
                             for kind in ('issuers', 'events', 'nonevents')})
    spec.update(updates)
    return spec


def test_audit_does_not_accept_definition_qualification_as_evidence(tmp_path):
    data = pd.DataFrame(dict(issuer_id=['unverified'], observation_at=['2020-01-01T00:00:00Z']))
    inputs = inputs_at(tmp_path, definition(qualification='QUALIFIED'), data)
    report = run_credit_risk(inputs, tmp_path)
    study = json.loads((tmp_path / 'study.json').read_text())
    assert report['qualification'] == 'DATA_LIMITED'
    assert study['result']['cohort']['counts']['mature_rows'] == 0
    assert study['result']['cohort']['audit'][0]['reasons']
    assert admission_bytes(inputs) > 256 * 1024**2


def test_pd_uses_mature_temporal_cohort_and_independent_evaluation(tmp_path, monkeypatch):
    from factorlab.research.credit_risk import models, evaluation
    seen = {}
    def fit(train, calibration, test, **kwargs):
        seen.update(train=train, calibration=calibration, test=test, kwargs=kwargs)
        return dict(predictions=test.assign(pd_raw=.5, pd=.5))
    monkeypatch.setattr(models, 'fit_pd', fit)
    monkeypatch.setattr(evaluation, 'evaluate', lambda predictions, **kwargs: dict(metrics={'brier': .25}))
    data, events = cohort_tables()
    report = run_credit_risk(inputs_at(tmp_path, pd_definition(), data, events), tmp_path)
    assert report['qualification'] == 'CONTROLLED'
    assert [len(seen[role]) for role in ('train', 'calibration', 'test')] == [4, 4, 4]
    assert seen['train'].label_mature_at.map(pd.Timestamp).max() < seen['calibration'].observation_at.min()
    study = json.loads((tmp_path / 'study.json').read_text())
    assert len(study['result']['fit']['predictions']) == 4
    assert study['result']['evaluation']['metrics']['brier'] == .25


def test_pd_sample_requirements_block_fit(tmp_path, monkeypatch):
    from factorlab.research.credit_risk import models
    def forbidden(*args, **kwargs):
        pytest.fail('DATA_LIMITED must not invoke fit')
    monkeypatch.setattr(models, 'fit_pd', forbidden)
    data, events = cohort_tables()
    spec = pd_definition(qualification='QUALIFIED')
    spec['sample_requirements']['min_train_events'] = 20
    report = run_credit_risk(inputs_at(tmp_path, spec, data, events), tmp_path)
    study = json.loads((tmp_path / 'study.json').read_text())
    assert report['qualification'] == 'DATA_LIMITED'
    assert study['result']['unmet_sample_requirements'] == ['min_train_events']
    assert study['result']['fit'] is None


def test_pd_rejects_undeclared_inputs_and_missing_sample_registration(tmp_path):
    data, _ = cohort_tables()
    inputs = inputs_at(tmp_path, pd_definition(), data)
    with pytest.raises(ValueError, match='consumed'):
        validate_inputs(inputs | {'financials': tmp_path / 'facts.csv'})
    spec = pd_definition()
    del spec['sample_requirements']
    inputs = inputs_at(tmp_path, spec, data)
    with pytest.raises(ValueError, match='sample requirements'):
        validate_inputs(inputs)


@pytest.mark.parametrize('method,function', [('survival', 'analyze_survival'),
    ('ratings', 'analyze_ratings'), ('portfolio', 'analyze_portfolio'), ('financial', 'analyze_financials')])
def test_method_dispatch_preserves_data_limited(tmp_path, monkeypatch, method, function):
    from importlib import import_module
    module = import_module('factorlab.research.credit_risk.' + method)
    def analyze(data, *, marker):
        assert marker == method
        assert data.value.tolist() == [1]
        return dict(status='DATA_LIMITED', tables={'coverage': pd.DataFrame({'n': [1]})}, metadata={})
    monkeypatch.setattr(module, function, analyze)
    inputs = inputs_at(tmp_path, definition(method, qualification='QUALIFIED', options={'marker': method}),
                       pd.DataFrame({'value': [1]}))
    report = run_credit_risk(inputs, tmp_path)
    assert report['qualification'] == 'DATA_LIMITED'
    study = json.loads((tmp_path / 'study.json').read_text())
    assert study['result']['tables']['coverage'] == [{'n': 1}]


def test_tracker_binds_credit_endpoint_split_and_calibration(tmp_path, monkeypatch):
    from factorlab.experiments.research_records import start_task, finish_task
    from factorlab.experiments.tracker import ExperimentTracker
    from factorlab.research.credit_risk import models, evaluation
    monkeypatch.setattr(models, 'fit_pd', lambda train, calibration, test, **kwargs:
                        dict(predictions=test.assign(pd_raw=.5, pd=.5)))
    monkeypatch.setattr(evaluation, 'evaluate', lambda predictions, **kwargs: dict(metrics={'brier': .25}))
    data, events = cohort_tables()
    inputs_at(tmp_path, pd_definition(), data, events)
    output = tmp_path / 'batch'
    manifest = {'commit': 'a' * 40}
    for identifier, strength in (('first', .5), ('second', 2.)):
        inputs_at(tmp_path, pd_definition(options={'penalty': 'l2', 'C': strength}), data, events)
        task = dict(id=identifier, entry='credit_risk', parameters={}, device='cpu',
                    memory_budget_mb=1024, gpu_memory_limit_mb=None, timeout_seconds=30,
                    inputs={'definition': 'definition.json', 'data': 'data.csv', 'events': 'events.csv'})
        record = start_task(task, manifest, tmp_path / 'manifest.json', output, {})
        directory = output / identifier
        directory.mkdir(parents=True, exist_ok=True)
        run_credit_risk({name: tmp_path / path for name, path in task['inputs'].items()}, directory)
        finish_task(record, directory, dict(state='SUCCEEDED'))
    tracker = ExperimentTracker(output / 'tracker', readonly=True)
    comparison = tracker.comparison_report(['first', 'second'])
    assert comparison['comparable']
    assert comparison['binding']['evaluation']['target_event'] == 'company_default'
    assert comparison['binding']['evaluation']['calibration_method'] == 'none'
    assert comparison['rows'][0]['prediction_metrics'] == {'brier': .25}
    reproduced = tracker.reproduction('first')
    assert reproduced['definition']['label']['cohort_id'] == 'controlled-issuer-cohort'
    assert reproduced['definition']['walk_forward']['split'] == pd_definition()['split']
    assert reproduced['run']['artifacts']['study.json']['sha256']


def test_discovery_and_manifest_contract_register_credit_risk():
    from factorlab.experiments.research_discovery import describe
    from factorlab.experiments.research_contracts import input_contract
    from factorlab.experiments.research_tasks import CPU_ENTRIES, PARAMETERS
    result = describe('credit_risk')
    assert result['entry'] == 'credit_risk'
    assert 'credit_risk' in CPU_ENTRIES
    assert PARAMETERS['credit_risk'] == set()
    assert input_contract('credit_risk', {})['required'] == ['definition', 'data']
