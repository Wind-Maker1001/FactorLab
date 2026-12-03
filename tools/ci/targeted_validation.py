"""Trusted collection and call-phase evidence for risk-selected test files."""
import argparse
import hashlib
import importlib.util
import json
import platform
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys

import pytest


SCHEMA = 'FACTORLAB_PR_RISK_V2'
_platform_spec = importlib.util.spec_from_file_location(
    'trusted_platform_contract', Path(__file__).with_name('platform_contract.py'))
_platform_contract = importlib.util.module_from_spec(_platform_spec)
_platform_spec.loader.exec_module(_platform_contract)
POSIX_NODES = _platform_contract.POSIX_NODES
platform_scope = _platform_contract.platform_scope
platform_exclusions = _platform_contract.platform_exclusions



SPECIAL_TESTS = {'tests/research/acceptance_colab_linux.py',
                 'tests/integrations/acceptance_runtime_capacity_linux.py'}


def matches_target(node, target):
    return node == target or node.startswith(target + '::') or node.startswith(target + '[')


def environment_targets(selection, environment=None):
    if environment is None:
        machine = platform.machine().lower()
        environment = (f'{sys.version_info.major}.{sys.version_info.minor}',
                       'windows-latest' if sys.platform == 'win32' else 'ubuntu-24.04',
                       'arm64' if machine in ('arm64', 'aarch64') else 'x64')
    if selection['scope'] == 'none':
        if selection['targets'] or selection['matrix'] or selection['capabilities']:
            raise ValueError('empty scope must not contain execution requirements')
        return []
    rows = selection['matrix']
    keys = [(row['python'], row['os'], row['arch']) for row in rows]
    if len(keys) != len(set(keys)):
        raise ValueError('duplicate execution environment')
    if any(version not in ('3.13', '3.14') or os not in ('windows-latest', 'ubuntu-24.04') or
           arch not in ('x64', 'arm64') for version, os, arch in keys):
        raise ValueError('unsupported execution environment')
    if set(selection['targets']) != set().union(*(set(row['targets']) for row in rows)):
        raise ValueError('environment targets differ from global target union')
    matches = [row for row, key in zip(rows, keys) if key == environment]
    if len(matches) != 1:
        raise ValueError('execution environment not selected by trusted plan')
    if matches[0]['scope'] == 'full':
        raise ValueError('full environment requires current inventory execution')
    return matches[0]['targets']


def validate_plan(repository, plan, environment=None):
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=repository, text=True).strip()
    if plan.get('schema') != SCHEMA or plan.get('head') != head:
        raise ValueError('risk plan schema or checkout head mismatch')
    targets = plan.get('targeted_tests')
    if (not isinstance(targets, list)
            or not all(isinstance(target, str) for target in targets)
            or len(set(targets)) != len(targets)):
        raise ValueError('targeted_tests must be a unique file list')
    if any('::' in target for target in targets):
        raise ValueError('targeted_tests must contain files, not nodes')
    if 'selection' in plan:
        targets = environment_targets(plan['selection'], environment)
        if (not isinstance(targets, list) or not all(isinstance(t, str) for t in targets)
                or len(set(targets)) != len(targets)):
            raise ValueError('selected targets must be a unique target list')
    tracked = subprocess.check_output(['git', 'ls-files', '--stage', '-z'], cwd=repository)
    modes = {}
    for entry in tracked.split(b'\0'):
        if entry:
            metadata, name = entry.decode('utf-8').split('\t', 1)
            mode, _, stage = metadata.split()
            modes[name] = (mode, stage)
    for selected in targets:
        target, *nodes = selected.split('::')
        if (not target or any(not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*(?:\[[^\r\n\x00]*\])?', node) for node in nodes)
                or '\\' in target or ':' in target
                or not (re.fullmatch(r'tests/(?:[A-Za-z0-9_.-]+/)*test_[A-Za-z0-9_.-]+\.py', target)
                        or target in SPECIAL_TESTS)
                or any(part in ('.', '..') or part.startswith('-') for part in target.split('/'))
                or PurePosixPath(target).as_posix() != target):
            raise ValueError('invalid targeted test path')
        if modes.get(target) not in (('100644', '0'), ('100755', '0')):
            raise ValueError('target must be a tracked regular file')
        path = repository
        for part in target.split('/'):
            path = path / part
            if path.is_symlink():
                raise ValueError('target must not traverse symlinks')
        if not stat.S_ISREG(path.stat().st_mode):
            raise ValueError('target must be a regular file')
    return targets


def historical_scope(targets):
    trusted = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(
        'trusted_validation_layers', trusted / 'tools/ci/validation_layers.py')
    layers = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(layers)
    nodes = layers.historical_nodes()
    return {node for node in nodes if any(matches_target(node, target) or
            ('::' not in node and target.split('::')[0] == node) for target in targets)}


def matrix_digest():
    matrix = Path(__file__).resolve().parents[2] / 'docs/ci/CI_BASELINE_FAILURE_MATRIX.csv'
    return hashlib.sha256(matrix.read_bytes()).hexdigest()


class TargetedObserver:
    def __init__(self, destination, targets=()):
        self.destination = destination
        self.platform_required = platform_scope(targets)
        self.platform_excluded = platform_exclusions(targets)
        self.historical = historical_scope(targets)
        self.historical_collected = []
        self.historical_files = sorted(node for node in self.historical if '::' not in node)
        self.selection_errors = []
        self.collected = []
        self.deselected = []
        self.reports = {}
        self.collection_errors = []

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, session, config, items):
        expected = self.historical - set(self.historical_files)
        self.historical_collected = sorted(item.nodeid for item in items if item.nodeid in expected)
        if set(self.historical_collected) != expected:
            self.selection_errors.append('historical targeted selection drift')
        collected = {item.nodeid for item in items}
        if not self.platform_required <= collected:
            self.selection_errors.append('platform targeted selection drift')
        excluded = expected | self.platform_excluded
        archive = [item for item in items if item.nodeid in excluded]
        items[:] = [item for item in items if item.nodeid not in excluded]
        config.hook.pytest_deselected(items=archive)

    def pytest_itemcollected(self, item):
        self.collected.append(item.nodeid)

    def pytest_deselected(self, items):
        self.deselected.extend(item.nodeid for item in items)

    def pytest_collectreport(self, report):
        if report.failed:
            self.collection_errors.append(report.nodeid)

    def pytest_runtest_logreport(self, report):
        phases = self.reports.setdefault(report.nodeid, {})
        if report.when in phases:
            self.selection_errors.append('duplicate execution phase: ' + report.nodeid)
        phases[report.when] = 'xfail' if hasattr(report, 'wasxfail') else report.outcome

    def pytest_sessionfinish(self, session, exitstatus):
        self.destination.write_text(json.dumps(dict(
            schema='FACTORLAB_TARGETED_EXECUTION_V3', collected=self.collected,
            platform=platform.system(), platform_excluded=sorted(self.platform_excluded),
            deselected=self.deselected, reports=self.reports,
            historical_collected=self.historical_collected,
            historical_collection_errors=self.historical_files,
            historical_status='BLOCKED' if self.historical else 'NOT_SELECTED',
            historical_matrix_sha256=matrix_digest(), selection_errors=self.selection_errors,
            collection_errors=self.collection_errors, exit_code=int(exitstatus)), indent=2) + '\n',
            encoding='utf-8')


def evidence_passed(path, targets, actual_exit_code=None):
    if not path.exists():
        return False
    evidence = json.loads(path.read_text(encoding='utf-8'))
    return execution_passed(evidence, targets, actual_exit_code)


def execution_passed(evidence, targets, actual_exit_code=None):
    nodes = evidence['collected']
    historical = historical_scope(targets)
    blocked_files = {node for node in historical if '::' not in node}
    blocked_nodes = historical - blocked_files
    inapplicable = platform_exclusions(targets)
    excluded = blocked_nodes | inapplicable
    current = set(nodes) - excluded
    return (evidence.get('schema') == 'FACTORLAB_TARGETED_EXECUTION_V3'
            and evidence['platform'] == platform.system()
            and evidence['platform_excluded'] == sorted(inapplicable)
            and platform_scope(targets) <= set(nodes)
            and not platform_scope(targets) & historical
            and evidence['historical_matrix_sha256'] == matrix_digest()
            and (actual_exit_code is None or actual_exit_code == evidence['exit_code'])
            and (evidence['exit_code'] == 0
                 or (evidence['exit_code'] == 5 and not current and bool(excluded)))
            and not evidence['collection_errors']
            and not evidence['selection_errors']
            and len(nodes) == len(set(nodes))
            and set(evidence['historical_collected']) == blocked_nodes
            and set(evidence['historical_collection_errors']) == blocked_files
            and evidence['historical_status'] == ('BLOCKED' if historical else 'NOT_SELECTED')
            and len(evidence['deselected']) == len(excluded)
            and set(evidence['deselected']) == excluded
            and excluded <= set(nodes)
            and all(any(matches_target(node, target) for target in targets) for node in nodes)
            and all(target.split('::')[0] in blocked_files or
                    any(matches_target(node, target) for node in nodes) for target in targets)
            and set(evidence['reports']) == current
            and all(evidence['reports'][node] ==
                    {'setup': 'passed', 'call': 'passed', 'teardown': 'passed'} for node in current))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execution-inventory', type=Path, required=True)
    targets_group = parser.add_mutually_exclusive_group()
    targets_group.add_argument('--target-file', action='append', default=[])
    targets_group.add_argument('--targets-json', type=Path)
    args, pytest_args = parser.parse_known_args()
    targets = args.target_file
    if args.targets_json is not None:
        targets = json.loads(args.targets_json.read_text(encoding='utf-8'))
        if (not isinstance(targets, list) or not targets
                or not all(isinstance(target, str) and target.startswith('tests/') for target in targets)
                or len(set(targets)) != len(targets)):
            raise ValueError('targets JSON must contain a nonempty unique test target list')
        pytest_args = [*targets, *pytest_args]
    observer = TargetedObserver(args.execution_inventory, targets)
    trusted = Path(__file__).resolve().parents[2]
    for name in observer.historical_files:
        if (Path.cwd() / name).read_bytes() != (trusted / name).read_bytes():
            raise ValueError('historical collection-blocked file changed: ' + name)
    pytest_args = [arg for arg in pytest_args if arg not in observer.historical_files]
    if targets and set(targets) == set(observer.historical_files):
        observer.pytest_sessionfinish(None, 0)
        return 0
    return pytest.main(pytest_args, plugins=[observer])


if __name__ == '__main__':
    raise SystemExit(main())
