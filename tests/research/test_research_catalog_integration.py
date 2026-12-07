"""Data and experiment catalog public namespaces remain independent."""
import json
import sys

from factorlab.experiments import research_batch
from tests.research.test_research_catalog import workspace, registry
from tests.research.test_research_data_supply import FakeClient, requirement


def test_joint_public_entrypoints(tmp_path, monkeypatch, capsys, workspace):
    def cli(*args):
        monkeypatch.setattr(sys, 'argv', ['factorlab-research', *map(str, args), '--json'])
        research_batch.main()
        return json.loads(capsys.readouterr().out)

    from factorlab.experiments import research_data_supply
    monkeypatch.setattr(research_data_supply, 'ReusingClient', FakeClient)
    FakeClient.calls = []
    data_catalog = tmp_path / 'assets.sqlite'
    versions = tmp_path / 'versions'
    requirements = tmp_path / 'requirements.json'
    requirements.write_text(json.dumps(requirement()), encoding='utf-8')
    plan = cli('supply-plan', '--version-store', versions, '--requirements', requirements)
    plan_path = tmp_path / 'plan.json'
    plan_path.write_text(json.dumps(plan), encoding='utf-8')
    supplied = cli('supply-execute', '--supply-plan', plan_path, '--output', tmp_path / 'supply')
    assert supplied['changed']
    cli('catalog', 'register', '--catalog', data_catalog, '--root-id', 'prices',
        '--root-kind', 'version_store', '--source', versions)
    assert cli('data', '--catalog', data_catalog)['assets']
    match_requirements = tmp_path / 'match.json'
    match_requirements.write_text(json.dumps({key: value for key, value in requirement().items()
                                             if key != 'datasets'}), encoding='utf-8')
    matched = cli('match', '--catalog', data_catalog, '--requirements', match_requirements)
    assert matched['candidates']
    assert cli('supply-plan', '--version-store', versions, '--requirements', requirements)['no_op']
    cli('catalog', 'refresh', '--catalog', data_catalog)
    cli('catalog', 'rebuild', '--catalog', data_catalog)

    root, make_tracker = workspace
    make_tracker('left')
    make_tracker('right')
    manifest = tmp_path / 'registry.json'
    manifest.write_text(json.dumps(registry(root, left='left', right='right')), encoding='utf-8')
    research_catalog = tmp_path / 'research.sqlite'
    cli('research-catalog', 'configure', '--catalog', research_catalog, '--registry', manifest)
    assert cli('research-catalog', 'refresh', '--catalog', research_catalog)['complete']
    assert len(cli('results', '--catalog', research_catalog)['records']) == 2
    for action in ('result', 'reproduce'):
        assert cli(action, 'same', '--catalog', research_catalog, '--store-id', 'left')
    refs = ('--run-ref', 'left:same', '--run-ref', 'right:same')
    assert isinstance(cli('compare', '--catalog', research_catalog, *refs)['comparable'], bool)
    assert cli('reuse', '--catalog', research_catalog, *refs)['outcome'] != 'PROVEN_IDENTICAL'
    assert cli('research-catalog', 'rebuild', '--catalog', research_catalog)['complete']
    assert cli('catalog', 'roots', '--catalog', data_catalog)['roots']
