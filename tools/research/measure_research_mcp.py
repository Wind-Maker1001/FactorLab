"""Measure installed stdio initialization, bounded calls and optional dependencies."""
import argparse
from importlib.metadata import distribution
import json
from pathlib import Path
import sys
from time import perf_counter

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
import psutil


def dependency_records():
    pending = ['mcp']
    seen = set()
    rows = []
    while pending:
        name = canonicalize_name(pending.pop())
        if name in seen:
            continue
        seen.add(name)
        item = distribution(name)
        rows.append(dict(name=item.metadata['Name'], version=item.version,
            license=item.metadata.get('License-Expression') or item.metadata.get('License'),
            classifiers=[value for value in item.metadata.get_all('Classifier', []) if 'License' in value],
            installed_bytes=sum(path.locate().stat().st_size for path in item.files or () if path.locate().is_file())))
        for raw in item.requires or ():
            requirement = Requirement(raw)
            if requirement.marker is None or requirement.marker.evaluate({'extra': ''}):
                pending.append(requirement.name)
    return sorted(rows, key=lambda row: row['name'].lower())


async def measure(python):
    parent = psutil.Process()
    before = {child.pid for child in parent.children()}
    started = perf_counter()
    params = StdioServerParameters(command=str(python), args=['-I', '-m', 'factorlab.experiments.research_mcp'])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            initialized = perf_counter() - started
            tools = await session.list_tools()
            discovered = perf_counter() - started
            call_started = perf_counter()
            capabilities = await session.call_tool('discover', {})
            call_elapsed = perf_counter() - call_started
            process, = [child for child in parent.children() if child.pid not in before]
            tree = [process, *process.children(recursive=True)]
            rss = sum(child.memory_info().rss for child in tree)
            cpu_before = sum(sum(child.cpu_times()[:2]) for child in tree)
            idle_started = perf_counter()
            # One bounded observation window, not polling for a process transition.
            await anyio.to_thread.run_sync(lambda: process.cpu_percent(interval=1.0))
            idle_window = perf_counter() - idle_started
            idle_cpu = 100 * (sum(sum(child.cpu_times()[:2]) for child in tree) - cpu_before) / idle_window
            value = dict(python=sys.version, initialize_seconds=initialized, tools_available_seconds=discovered,
                first_discover_seconds=call_elapsed, tool_count=len(tools.tools),
                tool_schema_utf8_bytes=len(tools.model_dump_json().encode()),
                discover_result_utf8_bytes=len(capabilities.model_dump_json().encode()),
                rss_bytes=rss, idle_cpu_percent=idle_cpu, idle_window_seconds=idle_window,
                process_scope='MCP_PROCESS_TREE', process_count=len(tree), dependencies=dependency_records())
    value['clean_shutdown'] = all(not psutil.pid_exists(child.pid) for child in tree)
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--python', type=Path, default=Path(sys.executable))
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    value = anyio.run(measure, args.python)
    args.output.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: value[key] for key in value if key != 'dependencies'}, indent=2))


if __name__ == '__main__':
    main()
