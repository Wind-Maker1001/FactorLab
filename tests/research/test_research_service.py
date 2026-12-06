import json

import pytest

from factorlab.experiments import research_service as service
from factorlab.experiments.tracker import ExperimentTracker
from tests.research.test_experiment_tracker import add, definition


def test_queries_preserve_evidence_and_readonly_store(tmp_path, definition):
    tracker = ExperimentTracker(tmp_path)
    definition['walk_forward']['qualification'] = 'DATA_LIMITED'
    tracker.create_experiment('e1', definition)
    add(tracker, 'failed', status='FAILED', portfolio_metrics={'net_return': -0.25})
    page = service.results(tmp_path, status='FAILED', limit=1)
    assert page['records'][0]['portfolio_metrics']['net_return'] == -0.25
    assert page['records'][0]['financial_qualification']['qualification'] == 'DATA_LIMITED'
    assert service.result(tmp_path, 'failed') == page['records'][0]
    assert service.reproduce(tmp_path, 'failed')['run']['command'] == ['python', 'research.py']


def test_missing_tracker_is_not_created(tmp_path):
    missing = tmp_path / 'missing'
    with pytest.raises(ValueError, match='Tracker index is absent'):
        service.results(missing)
    assert not missing.exists()


def test_plan_preserves_structured_refusal_and_legacy_exception(tmp_path):
    from factorlab.experiments.research_selection import ResourceRefusal
    manifest = tmp_path / 'manifest.json'
    task = dict(id='risk', entry='gbm', parameters={}, inputs={}, device='cpu',
                memory_budget_mb=1, gpu_memory_limit_mb=None, timeout_seconds=30,
                outputs=['report.json'])
    manifest.write_text(json.dumps(dict(schema_version=1, commit='a' * 40,
                                       timeout_seconds=60, budget_cu=0, tasks=[task])))
    report = service.plan(manifest)
    assert report['valid'] and not report['runnable']
    assert report['tasks'][0]['diagnostics'][0]['code'] == 'RESOURCE_REFUSED'
    with pytest.raises(ResourceRefusal):
        service.plan(manifest, json_output=False)


@pytest.mark.parametrize('contents', [None, '{invalid'])
def test_status_json_input_errors_match_mcp(tmp_path, monkeypatch, capsys, contents):
    import sys
    from factorlab.experiments import research_batch, research_mcp
    source = tmp_path / 'missing'
    if contents is not None:
        source.mkdir()
        (source / 'state.json').write_text(contents)
    monkeypatch.setattr(sys, 'argv', ['factorlab-research', 'status', '--source', str(source), '--json'])
    with pytest.raises(SystemExit) as exit:
        research_batch.main()
    assert exit.value.code == 2
    report = json.loads(capsys.readouterr().out)
    assert report['ok'] is False
    assert report['errors'][0]['code'] == 'RESEARCH_INPUT_ERROR'
    assert report['errors'][0]['path'] == '/source'
    with pytest.raises(research_mcp.ResearchInputError) as error:
        research_mcp._invoke('status', {'source': str(source)})
    assert error.value.path == '/source'
    assert str(error.value) == report['errors'][0]['message']
    if contents is None:
        assert not source.exists()


def test_match_accepts_structured_requirements(monkeypatch):
    from factorlab.experiments import research_data_discovery as discovery
    requirement = {'required': 'contract'}
    monkeypatch.setattr(service, 'data', lambda **options: dict(assets=['asset'], next_offset=3))
    def match_assets(assets, requirements):
        assert assets == ['asset']
        assert requirements is requirement
        return {'matches': []}
    monkeypatch.setattr(discovery, 'match_assets', match_assets)
    assert service.match(requirement) == dict(matches=[], next_offset=3, candidate_scope='SELECTED_PAGE')
