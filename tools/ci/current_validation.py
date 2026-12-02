"""Sharding and controller-owned execution evidence over the frozen selector."""
import json
from pathlib import Path
import time

import pytest
from . import validation_layers

TRUSTED_SPEC = None


def pytest_addoption(parser):
    validation_layers.pytest_addoption(parser)
    parser.addoption('--current-shard', type=int, choices=range(4))
    parser.addoption('--current-shard-count', type=int, choices=(3, 4), default=3)
    parser.addoption('--historical-only', action='store_true')
    parser.addoption('--execution-inventory', type=Path)
    parser.addoption('--current-split-module', action='append', default=[])


def pytest_configure(config):
    if hasattr(config, 'workerinput'):
        destination = config.getoption('--current-layer-inventory')
        config.option.current_layer_inventory = destination.with_name(
            destination.stem + '-' + config.workerinput['workerid'] + destination.suffix)
    config.pluginmanager.register(ExecutionInventory(config), 'factorlab-execution-inventory')


@pytest.hookimpl(optionalhook=True)
def pytest_xdist_make_scheduler(config, log):
    from .parallel_scheduler import ModuleScheduling
    return ModuleScheduling(config, log)


def pytest_ignore_collect(collection_path, config):
    if not config.getoption('--historical-only'):
        return validation_layers.pytest_ignore_collect(collection_path, config)


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    destination = config.getoption('--current-layer-inventory')
    if config.getoption('--historical-only'):
        historical = validation_layers.historical_nodes()
        keep = [item for item in items if item.nodeid in historical]
        observed = {item.nodeid for item in keep}
        expected = {node for node in historical if '::' in node}
        if observed != expected:
            raise pytest.UsageError('historical isolated selection drift')
        config.hook.pytest_deselected(items=[item for item in items if item.nodeid not in historical])
        items[:] = keep
        inventory = dict(schema='FACTORLAB_HISTORICAL_ISOLATION_V1',
                         historical_collected=sorted(observed),
                         historical_collection_errors=sorted(historical - expected))
    else:
        # This frozen selector produces the complete nonhistorical inventory first.
        validation_layers.pytest_collection_modifyitems(config, items)
        inventory = json.loads(destination.read_bytes())
        shard = config.getoption('--current-shard')
        shard_count = config.getoption('--current-shard-count')
        if shard is not None and shard >= shard_count:
            raise pytest.UsageError('current shard must be less than shard count')
        if shard is not None:
            import sys
            from .sharding import TIMINGS, binding, module_plan, partition, runtime_weights
            version = f'{sys.version_info.major}.{sys.version_info.minor}'
            if TRUSTED_SPEC is not None:
                spec = TRUSTED_SPEC
                if spec['shard_count'] != shard_count:
                    raise pytest.UsageError('shard count differs from trusted plan')
                weights = spec['weights']['versions'][version]['module_seconds']
                inventory['sharding'] = binding(spec, version, inventory['current'])
            else:
                weights = runtime_weights(TIMINGS.read_bytes(), version)
            inventory['module_plan'] = module_plan(inventory['current'], weights)
            nodes = set(partition(inventory['current'], weights, shard_count)[shard])
            config.hook.pytest_deselected(items=[item for item in items if item.nodeid not in nodes])
            items[:] = [item for item in items if item.nodeid in nodes]
        from .platform_contract import current_platform_scope, platform_exclusions
        required = current_platform_scope(inventory['current'])
        if not required.issubset(inventory['current']):
            raise pytest.UsageError('current platform contract nodes missing from collection')
        excluded = platform_exclusions({node.split('::')[0] for node in required})
        inventory['platform_excluded'] = sorted(excluded)
        config.hook.pytest_deselected(items=[item for item in items if item.nodeid in excluded])
        items[:] = [item for item in items if item.nodeid not in excluded]
        inventory.update(shard=shard, shard_count=shard_count)
    inventory['selected'] = [item.nodeid for item in items]
    destination.write_text(json.dumps(inventory, indent=2) + '\n', encoding='utf-8')


class ExecutionInventory:
    def __init__(self, config):
        self.path = config.getoption('--execution-inventory')
        self.started = []
        self.completed = []
        self.collection_errors = []
        self.reports = {}
        self.report_errors = []
        self.selection = config.getoption('--current-layer-inventory')
        self.config = config
        self.durations = {}
        self.workers = {}
        self.node_workers = {}
        self.worker_collections = {}
        self.started_at = time.perf_counter()

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodeready(self, node):
        self.workers[node.gateway.id] = dict(status='RUNNING')

    @pytest.hookimpl(optionalhook=True)
    def pytest_xdist_node_collection_finished(self, node, ids):
        self.worker_collections[node.gateway.id] = list(ids)
        if self.worker_collections and any(
                value != list(ids) for value in self.worker_collections.values()):
            self.report_errors.append('worker collection mismatch')

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node, error):
        worker = node.gateway.id
        self.workers[worker] = dict(status='FAILED' if error else 'FINISHED',
                                  error=str(error) if error else None)
        if error:
            self.report_errors.append('worker exited abnormally: ' + worker)
            return
        inventory = node.workeroutput['factorlab_selection']
        if self.selection.exists():
            if json.loads(self.selection.read_bytes()) != inventory:
                self.report_errors.append('worker selection mismatch')
        else:
            self.selection.write_text(json.dumps(inventory, indent=2) + '\n', encoding='utf-8')

    def pytest_runtest_logstart(self, nodeid, location):
        self.started.append(nodeid)

    def pytest_runtest_logreport(self, report):
        phases = self.reports.setdefault(report.nodeid, {})
        if report.when in phases:
            self.report_errors.append('duplicate execution phase: ' + report.nodeid)
        phases[report.when] = 'xfail' if hasattr(report, 'wasxfail') else report.outcome
        self.durations.setdefault(report.nodeid, {})[report.when] = report.duration
        worker = getattr(report, 'worker_id', 'serial')
        previous = self.node_workers.setdefault(report.nodeid, worker)
        if previous != worker:
            self.report_errors.append('test moved between workers: ' + report.nodeid)
        if report.when == 'teardown':
            self.completed.append(report.nodeid)

    def pytest_collectreport(self, report):
        if report.failed:
            self.collection_errors.append(report.nodeid)

    def pytest_sessionfinish(self, session, exitstatus):
        if hasattr(self.config, 'workerinput'):
            self.config.workeroutput['factorlab_selection'] = json.loads(self.selection.read_bytes())
            return
        worker_count = session.config.getoption('numprocesses', default=0) or 0
        if worker_count and (len(self.workers) != worker_count or any(
                worker['status'] != 'FINISHED' for worker in self.workers.values())):
            self.report_errors.append('not all required workers finished')
        evidence = dict(schema='FACTORLAB_ACTUAL_TEST_EXECUTION_V1', started=self.started,
                        completed=self.completed, collection_errors=self.collection_errors,
                        reports=self.reports, report_errors=self.report_errors, exit_code=int(exitstatus),
                        phase_seconds=self.durations, node_workers=self.node_workers,
                        workers=self.workers, worker_count=worker_count,
                        worker_collections=self.worker_collections,
                        elapsed_seconds=time.perf_counter() - self.started_at)
        if self.selection.exists():
            inventory = json.loads(self.selection.read_bytes())
            if 'sharding' in inventory:
                evidence['sharding'] = inventory['sharding']
        self.path.write_text(json.dumps(evidence, indent=2) + '\n', encoding='utf-8')
