"""Explicit software orchestration doubles, never financial qualification.

Only marked legacy CLI orchestration suites replace the new external financial
boundary. Their numerical, provenance, temporal and failure assertions remain
unchanged. Admission tests are unmarked and always execute the real gate.
"""
import socket

import pytest

from tools.ci.run_checks import HISTORY_NODES, runtime_targets


def pytest_configure(config):
    if config.args_source is pytest.Config.ArgsSource.TESTPATHS:
        config.args[:] = runtime_targets()
        config.option.deselect = [*(config.option.deselect or []), *HISTORY_NODES]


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
