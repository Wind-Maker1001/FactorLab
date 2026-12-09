import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
BASELINE = "39eecf869c9c2075ba3f6e3c76aeba3338c63432"


def test_protected_tracked_content_is_unchanged():
    changed = subprocess.check_output(
        ["git", "diff", BASELINE, "--name-only", "--diff-filter=MDR"],
        cwd=ROOT,
        text=True,
    ).splitlines()
    # The user-authorized P0 repair has exact postimages; all other historical
    # content retains the original prohibition. No blanket gate exception.
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "independent_research_checks", ROOT / ".github/scripts/ci/research_checks.py"
    )
    controller = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(controller)
    security = controller.load_security_revision(ROOT)
    revision = security.load_revision(ROOT)
    assert security.read_registry(ROOT)["version"] == "STATUS_ADAPTER_SOLO_PRESERVATION_V1"
    predecessor = ROOT / "docs/research/evidence/c01-solo-v1/version-registry.json"
    assert json.loads(predecessor.read_bytes())["version"] == "CSMAR_RAW_SOLO_PRESERVATION_V2"
    approved = (set(revision["files"]) | (set(controller.SECURITY_CONTROL_FILES) - {controller.SECURITY_CHECKER_PATH})) if revision else set()
    assert set(changed) <= approved
    assert (
        json.loads(
            (
                ROOT
                / "docs/research/evidence/ci-runtime-optimization-v1/baseline-collection.json"
            ).read_text()
        )["all_ids_count"]
        == 3144
    )

