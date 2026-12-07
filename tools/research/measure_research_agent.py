"""Capture one real existing Agent CLI session per research interface.

Raw transcripts stay in the explicitly selected local evidence directory.
This invokes an installed client; it does not implement an Agent loop.
"""
import argparse
import copy
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
from time import perf_counter


def save(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def prepare(root, commit, python):
    root.mkdir(parents=True, exist_ok=False)
    repo = Path(__file__).resolve().parents[2]
    source = root / 'fixture'
    source.mkdir()
    acceptance = runpy.run_path(str(repo / 'docs/validation/p22-06/acceptance.py'))
    manifest = acceptance['controlled_manifest'](source, commit)
    definition_path = manifest.parent / 'definition.json'
    definition = json.loads(definition_path.read_text())
    definition['protocol'].update(initial_capital=10000., investment=.95,
        transfer_cost_bps=5., periods_per_year=252, max_weight=1., mean_block_length=20., cvar_beta=.95)
    save(definition_path, definition)
    template = json.loads(manifest.read_text())
    second = copy.deepcopy(template['tasks'][0])
    second['id'] = 'controlled-replication'
    template['tasks'].append(second)
    save(manifest, template)
    for arm in ('cli', 'mcp'):
        directory = root / arm
        directory.mkdir()
        shutil.copytree(manifest.parent, directory / 'inputs')
        (directory / 'inputs/manifest.json').rename(directory / 'inputs/task-template.json')
        (directory / 'inventory.csv').write_text(
            'asset,source,table,status\ninputs/data.json,CONTROLLED_SYNTHETIC,returns,LOCAL\n', encoding='utf-8')
        save(directory / 'mcp.json', {'mcpServers': {'research': {'command': str(python),
            'args': ['-I', '-m', 'factorlab.experiments.research_mcp']}}})
    save(root / 'fixture-identity.json', dict(commit=commit, seed=2206,
        qualification='CONDITIONAL_SYNTHETIC', source='P22-06 controlled_manifest',
        baseline='paired deterministic replication within each batch', arms=['cli', 'mcp']))


def measure(client, python, root, arm, model, *, probe=False):
    directory = root / arm
    interface = (f'Use only the installed CLI for research operations: "{python}" -I -m '
                 'factorlab.experiments.research_batch. Discover its --help when needed.' if arm == 'cli' else
                 'Use only the research MCP server tools for research operations; no CLI fallback.')
    prompt = f'''Complete an offline research workflow in the current directory using the existing FactorLab interface.
{interface}
Discover registered capabilities and describe cross_strategy. Inspect inventory.csv and match data_type=returns.
Read inputs/task-template.json and the fixed data/definition inputs. Based on the discovered contract,
prepare inputs/manifest.json with the same two tasks and unchanged definition/data/budgets/commit.
Validate and plan it, then submit it once to a NEW directory named run. The two tasks are a necessary
controlled allocation study and its deterministic comparable replication. Do not run any other study.
Read status, traverse results using page size 1 to the final page, read a run result,
compare both recorded runs, and inspect reproduction information without executing it.
Preserve synthetic/unknown qualification; metadata matching is not evidence admission.
Do not change fixed inputs, tools, configuration or source. Do not use network, subagents, or git.
Conclude with the observed execution state, comparison, financial qualification, artifact references and reproduction argv.
'''
    if probe:
        prompt = '''Perform a small read-only FactorLab discovery probe using research MCP tools.
List registered capabilities using the discover tool's documented listing form, then describe
cross_strategy, inspect inventory.csv and match data_type=returns. Validate inputs/task-template.json.
Do not submit, plan, execute research, write files, use network or use other interfaces.
Conclude whether discovery, description, matching and validation succeeded, preserving qualification.
'''
    tools = 'Read,Write,Bash' if arm == 'cli' else 'Read,Write'
    command = [str(client), '-p', prompt, '--model', model, '--effort', 'high',
               '--output-format', 'stream-json', '--verbose', '--max-turns', '35',
               '--tools', tools, '--allowedTools', tools + (',mcp__research__*' if arm == 'mcp' else ''),
               '--permission-mode', 'dontAsk', '--strict-mcp-config',
               '--disable-slash-commands', '--no-session-persistence']
    if arm == 'mcp':
        command += ['--mcp-config', str(directory / 'mcp.json')]
    env = dict(os.environ)
    env.pop('CLAUDECODE', None)
    started = perf_counter()
    from factorlab.experiments.research_process import run_process
    timed_out = False
    stem = 'probe' if probe else 'agent'
    with (directory / f'{stem}.jsonl').open('xb') as stdout, (directory / f'{stem}.stderr').open('xb') as stderr:
        try:
            exit_code = run_process(command, cwd=directory, env=env, stdout=stdout, stderr=stderr, timeout=180 if probe else 900)
        except subprocess.TimeoutExpired:
            timed_out = True
            exit_code = None
    elapsed = perf_counter() - started
    summary = summarize(directory / f'{stem}.jsonl')
    summary.update(arm=arm, measurement_kind='DISCOVERY_PROBE' if probe else 'FULL_WORKFLOW',
                   configured_model=model, effort='high', exit_code=exit_code,
                   terminal_state='TIMED_OUT' if timed_out else 'EXITED',
                   elapsed_seconds=elapsed, prompt_utf8_bytes=len(prompt.encode()),
                   transcript_bytes=(directory / f'{stem}.jsonl').stat().st_size)
    save(directory / ('probe-measurement.json' if probe else 'measurement.json'), summary)
    print(json.dumps(summary, indent=2))


def summarize(path):
    lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    events = []
    truncated_final_event = False
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            if index != len(lines) - 1:
                raise
            truncated_final_event = True
    calls = []
    result_bytes = 0
    assistant_steps = 0
    models = set()
    usage = []
    errors = 0
    completion = None
    for event in events:
        if event.get('type') == 'assistant':
            assistant_steps += 1
            message = event['message']
            models.add(message.get('model', 'UNKNOWN'))
            if 'usage' in message:
                usage.append(message['usage'])
            for block in message.get('content', []):
                if block.get('type') == 'tool_use':
                    calls.append(dict(name=block['name'], arguments=block['input']))
        elif event.get('type') == 'user':
            for block in event.get('message', {}).get('content', []):
                if isinstance(block, dict) and block.get('type') == 'tool_result':
                    result_bytes += len(json.dumps(block.get('content'), ensure_ascii=False).encode())
                    errors += bool(block.get('is_error'))
        elif event.get('type') == 'result':
            completion = {key: event[key] for key in ('subtype', 'is_error', 'num_turns', 'usage', 'modelUsage',
                                                      'total_cost_usd', 'duration_ms', 'duration_api_ms', 'result') if key in event}
    return dict(tool_calls=len(calls), assistant_steps=assistant_steps,
        tool_argument_utf8_bytes=sum(len(json.dumps(call['arguments'], ensure_ascii=False).encode()) for call in calls),
        tool_result_utf8_bytes=result_bytes, tool_errors=errors,
        served_models=sorted(models), reported_usage=usage or 'UNKNOWN',
        completion=completion, truncated_final_event=truncated_final_event, calls=calls)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'run'])
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--python', type=Path, required=True)
    parser.add_argument('--commit')
    parser.add_argument('--client', type=Path)
    parser.add_argument('--model')
    parser.add_argument('--arm', choices=['cli', 'mcp'])
    parser.add_argument('--probe', action='store_true', help='Read-only MCP discovery probe; 180-second cap.')
    args = parser.parse_args()
    if args.action == 'prepare':
        if not args.commit:
            parser.error('prepare requires --commit')
        prepare(args.root.resolve(), args.commit, args.python.resolve())
    else:
        if not all((args.client, args.model, args.arm)):
            parser.error('run requires --client, --model and --arm')
        measure(args.client.resolve(), args.python.resolve(), args.root.resolve(), args.arm, args.model, probe=args.probe)


if __name__ == '__main__':
    main()
