"""Current-domain selection remains separate from historical certification."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("local_acceptance", ROOT / "tools/ci/run_checks.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def test_current_domains_and_root_globs_follow_pytest_configuration(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths = ["tests/trading", "tests/integrations", '
        '"tests/prediction", "tests/new_domain", "tests/test_*.py"]\n', encoding="utf-8")
    names = ["tests/trading/test_orders.py", "tests/integrations/test_gateway.py",
             "tests/prediction/test_market.py", "tests/new_domain/test_new.py",
             "tests/test_entrypoint.py", "tests/test_install.py"]
    for name in names + ["tests/validation/test_history.py", "tests/helper.py"]:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    assert runner.current_targets() == ["tests/integrations", "tests/new_domain", "tests/prediction",
                                        "tests/test_entrypoint.py", "tests/test_install.py", "tests/trading"]
    selected = set(runner.runtime_targets())
    assert set(names) <= selected
    assert "tests/validation/test_history.py" not in selected
    assert "tests/helper.py" not in selected


def test_history_exclusions_and_mixed_synthetic_reinclusions_survive():
    selected = runner.runtime_targets()
    assert {'tests/trading/test_financing_snapshot_storage.py',
            'tests/integrations/test_alpaca_market_data.py',
            'tests/test_runtime_capacity.py'} <= set(selected)
    assert any(name.startswith('tests/prediction/test_') for name in selected)
    assert not set(runner.UPSTREAM_BOUND).intersection(selected)
    assert not set(runner.PUBLISHED_HISTORY).intersection(selected)
    assert all(node not in selected for node in runner.HISTORY_NODES)
    assert any(node.startswith("tests/market_admission/test_p1_review.py::") for node in selected)
    assert "tests/research/status_candidate/test_preservation.py::test_source_identity_includes_the_integrated_adapter" in selected
    assert {"tests/evidence/test_pit_archive_verifiers.py::" + name
            for name in runner.ARCHIVE_UNIT_FUNCTIONS} <= set(selected)
    # File targets containing history nodes are retained; main deselects only those nodes.
    assert all(node.split("::", 1)[0] in selected for node in runner.HISTORY_NODES)


def test_missing_declared_domain_fails_instead_of_silently_shrinking(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths = ["tests/missing"]\n', encoding="utf-8")
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    with pytest.raises(FileNotFoundError, match="declared pytest testpath missing"):
        runner.current_targets()
