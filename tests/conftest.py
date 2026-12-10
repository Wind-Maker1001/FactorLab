"""Explicit software orchestration doubles, never financial qualification.

Only marked legacy CLI orchestration suites replace the new external financial
boundary. Their numerical, provenance, temporal and failure assertions remain
unchanged. Admission tests are unmarked and always execute the real gate.
"""
import socket
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from tools.ci.run_checks import HISTORY_NODES, runtime_targets


def pytest_configure(config):
    if config.args_source is pytest.Config.ArgsSource.TESTPATHS:
        config.args[:] = runtime_targets()
        config.option.deselect = [*(config.option.deselect or []), *HISTORY_NODES]


@pytest.fixture
def repository_tmp_path():
    """Keep relative-path fixtures on the checkout volume on Windows."""
    with TemporaryDirectory(prefix=".test-relative-", dir=Path(__file__).resolve().parents[1]) as directory:
        yield Path(directory)


@pytest.fixture
def research_task_receipts(tmp_path, monkeypatch):
    """Bind in-process orchestration doubles to real Runner recovery receipts."""
    import json
    from factorlab.experiments import research_batch
    from factorlab.experiments.research_records import start_task, finish_task
    from factorlab.experiments.research_recovery import installed_identity, task_identity

    def configure(commit):
        package = tmp_path / 'synthetic-installed-package'
        resources = package / 'resources'
        resources.mkdir(parents=True)
        (resources / 'research-build.json').write_text(
            json.dumps(dict(commit=commit)), encoding='utf-8')
        monkeypatch.setattr(research_batch, 'files', lambda name: package)

        def record(manifest_path, output):
            manifest_path, output = Path(manifest_path), Path(output)
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            installed = installed_identity(research_batch.installed_commit(manifest['commit']))
            identities = {}
            for task in manifest['tasks']:
                directory = output / task['id']
                recovery = task_identity(task, manifest, manifest_path, installed, identities)
                started = start_task(task, manifest, manifest_path, output, identities,
                    directory=directory, recovery_identity=recovery)
                finish_task(started, directory, dict(state='SUCCEEDED'))
        return record
    return configure


@pytest.fixture(autouse=True, scope="module")
def synthetic_cli_admission(request):
    if not any(
        marker.name == "usefixtures" and "synthetic_cli_admission" in marker.args
        for marker in request.node.iter_markers()
    ):
        yield
        return
    import factorlab.application.forward_workflow as service_application_forward_workflow
    import factorlab.data.admission as service_data_admission

    def offline(*args, **kwargs):
        raise AssertionError("synthetic orchestration must remain offline")

    def software_boundary(*args, **kwargs):
        return {
            "schema": "SOFTWARE_ORCHESTRATION_TEST_DOUBLE_V1",
            "status": "SOFTWARE_ONLY", "formal_admission": False,
            "execution_admission": False, "financial_data_qualified": False,
            "no_live_money": True,
        }

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket.socket, "connect", offline)
        patch.setattr(socket, "create_connection", offline)
        patch.setattr(service_data_admission, 'assert_formal_market_admission', software_boundary)
        patch.setattr(service_application_forward_workflow, '_admit_forward_evaluation', software_boundary)
        yield
