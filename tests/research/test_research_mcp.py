import json
import sys

import pytest

pytest.importorskip('mcp')
import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from factorlab.experiments import research_discovery, research_service
from factorlab.experiments.tracker import ExperimentTracker
from tests.research.test_experiment_tracker import add, definition


def session_test(function):
    async def run():
        parameters = StdioServerParameters(command=sys.executable,
            args=['-I', '-m', 'factorlab.experiments.research_mcp'])
        async with stdio_client(parameters) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                await function(session)
    anyio.run(run)


def test_stdio_discovery_errors_and_no_write(tmp_path):
    async def check(session):
        tools = (await session.list_tools()).tools
        assert len(tools) == 11
        assert all(tool.annotations.readOnlyHint == (tool.name != 'submit') for tool in tools)
        discover = next(tool for tool in tools if tool.name == 'discover')
        assert discover.inputSchema['required'] == []
        assert discover.inputSchema['additionalProperties'] is False
        assert discover.inputSchema['properties'] == {}
        describe = next(tool for tool in tools if tool.name == 'describe')
        assert describe.inputSchema['required'] == ['entry']
        for invented in ('list', 'all'):
            rejected = await session.call_tool('describe', {'entry': invented})
            assert rejected.isError
            assert rejected.structuredContent['errors'][0]['path'] == '/entry'
        report = await session.call_tool('discover', {})
        assert report.structuredContent == research_discovery.capabilities()
        assert json.loads(report.content[0].text) == report.structuredContent
        report = await session.call_tool('describe', {'entry': 'cross_strategy'})
        assert report.structuredContent == research_discovery.describe('cross_strategy')
        for name, args, path in [('validate', {}, '/manifest'),
                                 ('results', {'tracker': str(tmp_path / 'missing'), 'limit': True}, '/limit'),
                                 ('compare', {'tracker': 'none', 'run_ids': ['same', 'same']}, '/run_ids')]:
            report = await session.call_tool(name, args)
            assert report.isError
            assert report.structuredContent['errors'][0]['path'] == path
        for name, arguments in (
                ('results', {}), ('result', {'run_id': 'r1'}),
                ('reproduce', {'run_id': 'r1'}), ('compare', {'run_ids': ['r1', 'r2']})):
            report = await session.call_tool(name, {'tracker': str(tmp_path / 'missing')} | arguments)
            assert report.isError
            assert report.structuredContent['errors'][0]['path'] == '/tracker'
            assert not (tmp_path / 'missing').exists()
        report = await session.call_tool('data', {'inventory': str(tmp_path / 'absent.csv')})
        assert report.structuredContent['errors'][0]['path'] == '/inventory'
        malformed = tmp_path / 'malformed.csv'
        malformed.write_text('asset,table\na,returns\n')
        report = await session.call_tool('data', {'inventory': str(malformed)})
        assert report.isError and report.structuredContent['errors'][0]['path'] == '/inventory'
        output = tmp_path / 'unused'
        report = await session.call_tool('submit', {'manifest': str(tmp_path / 'absent.json'), 'output': str(output)})
        assert report.isError and report.structuredContent['errors'][0]['path'] == '/manifest'
        assert not output.exists()
    session_test(check)


@pytest.mark.parametrize('name, arguments', [
    ('results', {}), ('result', {'run_id': 'r1'}),
    ('reproduce', {'run_id': 'r1'}), ('compare', {'run_ids': ['r1', 'r2']})])
def test_tracker_existence_check_owned_by_service(tmp_path, definition, monkeypatch, name, arguments):
    from pathlib import Path
    from factorlab.experiments.research_mcp import _invoke, ResearchInputError

    tracker = ExperimentTracker(tmp_path / 'tracker')
    tracker.create_experiment('e1', definition)
    for run_id in ('r1', 'r2'):
        add(tracker, run_id)
    index = tracker.root / 'index.sqlite3'
    original = Path.is_file
    probes = []

    def is_file(path):
        if path == index:
            probes.append(path)
        return original(path)

    monkeypatch.setattr(Path, 'is_file', is_file)
    _invoke(name, dict(tracker=str(tracker.root), **arguments))
    assert len(probes) == 1

    missing = tmp_path / 'missing'
    with pytest.raises(research_service.MissingTrackerIndex):
        getattr(research_service, name)(missing, **arguments)
    with pytest.raises(ResearchInputError) as error:
        _invoke(name, dict(tracker=str(missing), **arguments))
    assert error.value.path == '/tracker'
    assert not missing.exists()


def test_stdio_tracker_pages_comparison_and_artifact_reference(tmp_path, definition):
    tracker = ExperimentTracker(tmp_path / 'tracker')
    tracker.create_experiment('e1', definition)
    artifact = tmp_path / 'huge.bin'
    with artifact.open('wb') as stream:
        stream.truncate(1024 ** 3)
    for identifier in ('r1', 'r2', 'r3'):
        add(tracker, identifier, artifacts={'model': {'path': str(artifact)}})

    async def check(session):
        args = {'tracker': str(tracker.root), 'limit': 2}
        page = await session.call_tool('results', args)
        assert not page.isError
        assert page.structuredContent == research_service.results(tracker.root, limit=2)
        assert len(page.content[0].text) < 30000
        second = await session.call_tool('results', args | {'after': page.structuredContent['next_cursor']})
        assert [row['run_id'] for row in second.structuredContent['records']] == ['r3']
        assert second.structuredContent['next_cursor'] is None
        report = await session.call_tool('results', {'tracker': str(tracker.root), 'after': '../bad'})
        assert report.isError and report.structuredContent['errors'][0]['path'] == '/after'
        report = await session.call_tool('result', {'tracker': str(tracker.root), 'run_id': 'absent'})
        assert report.isError and report.structuredContent['errors'][0]['path'] == '/run_id'
        for name in ('result', 'reproduce'):
            report = await session.call_tool(name, {'tracker': str(tracker.root), 'run_id': 'r1'})
            assert report.structuredContent == getattr(research_service, name)(tracker.root, 'r1')
        report = await session.call_tool('compare', {'tracker': str(tracker.root), 'run_ids': ['r1', 'r2']})
        assert report.structuredContent == research_service.compare(tracker.root, ['r1', 'r2'])
    session_test(check)


def test_model_output_redacts_reproduction_without_changing_receipts(tmp_path, definition):
    from mcp import types
    from factorlab.experiments.research_mcp import create_server

    tracker = ExperimentTracker(tmp_path / 'tracker')
    tracker.create_experiment('e1', definition)
    command = [sys.executable, '-m', 'research', '--seed', '42', '--api-token', 'split-secret',
               '--password=inline-secret', 'API_KEY=assignment-secret', '--output', str(tmp_path)]
    environment = {'python': '3.14', 'threads': 2, 'nested': {'API_TOKEN': 'env-secret'}}
    receipt = add(tracker, command=command, environment=environment)

    async def check():
        server = create_server()
        for name in ('result', 'reproduce'):
            response = await server.request_handlers[types.CallToolRequest](types.CallToolRequest(
                method='tools/call', params=types.CallToolRequestParams(
                    name=name, arguments={'tracker': str(tracker.root), 'run_id': 'r1'})))
            result = response.root
            assert not result.isError
            assert json.loads(result.content[0].text) == result.structuredContent
            text = result.content[0].text
            assert all(secret not in text for secret in
                       ('split-secret', 'inline-secret', 'assignment-secret', 'env-secret'))
            assert json.dumps(sys.executable) in text
            assert json.dumps(str(tmp_path)) in text
            assert '42' in text
            if name == 'reproduce':
                assert result.structuredContent['run']['environment'] == {
                    'python': '3.14', 'threads': 2, 'nested': {'API_TOKEN': '[REDACTED]'}}
        assert tracker.get_run('r1') == receipt
        assert research_service.reproduce(tracker.root, 'r1')['run']['command'] == command

    anyio.run(check)


def test_stdio_data_page_and_manifest_diagnostics(tmp_path):
    inventory = tmp_path / 'inventory.csv'
    inventory.write_text('asset,source,table\na.csv,test,returns\nb.csv,test,returns\nc.csv,test,returns\n')
    manifest = tmp_path / 'invalid.json'
    manifest.write_text('{}')

    async def check(session):
        args = {'inventory': str(inventory), 'limit': 1, 'requirements': {'data_type': 'returns'}}
        report = await session.call_tool('data', args)
        assert report.structuredContent == research_service.match({'data_type': 'returns'}, inventory=inventory, limit=1)
        assert report.structuredContent['next_offset'] == 1
        report = await session.call_tool('validate', {'manifest': str(manifest)})
        assert report.isError
        assert report.structuredContent == research_discovery.validate_report(manifest)
        report = await session.call_tool('plan', {'manifest': str(manifest)})
        assert report.structuredContent == research_service.plan(manifest)
    session_test(check)
