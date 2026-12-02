"""Security contracts for caller-selected specialty workflows."""
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ("demo-cloud-runtime", "disaster-recovery", "grid-economics")


def load(name):
    return yaml.safe_load((ROOT / ".github/workflows" / f"{name}.yml").read_text())


@pytest.mark.parametrize("name", WORKFLOWS)
def test_specialty_call_identity_and_permissions(name):
    workflow = load(name)
    triggers = workflow.get("on", workflow.get(True))
    assert set(triggers) == {"workflow_call", "workflow_dispatch"}
    for key in ("trusted_base", "subject", "risk_sha256"):
        assert triggers["workflow_call"]["inputs"][key] == {"type": "string", "required": True}
    assert workflow["permissions"] == {"contents": "read"}
    assert "concurrency" not in workflow
    for name, job in workflow["jobs"].items():
        if name == "lightweight-mailbox-parity":
            assert not any(s.get("uses", "").startswith("actions/checkout@") for s in job["steps"])
            continue
        assert job["permissions"] == {"contents": "read"}
        steps = job["steps"]
        checkouts = [step for step in steps if step.get("uses", "").startswith("actions/checkout@")]
        assert all(step["with"]["persist-credentials"] is False for step in checkouts)
        candidate = next(step for step in checkouts if step["with"]["path"] == "candidate" and "ref" in step["with"])
        assert candidate["with"]["ref"] == "${{ inputs.trusted_base }}"
        assert candidate["with"]["fetch-depth"] == 0
        dispatch = next(step for step in checkouts if "ref" not in step["with"])
        assert dispatch["if"] == "${{ github.event_name != 'pull_request_target' && inputs.risk_sha256 == '' }}"
        trusted = next(step for step in checkouts if step["with"]["path"] == "trusted")
        assert trusted["with"]["ref"] == "${{ inputs.trusted_base }}"
        assert any(step.get("with", {}).get("name") == "pr-risk" and step["with"]["path"] == "trusted-risk" for step in steps)
        merge = next(step for step in steps if "pr_merge_ref.py" in step.get("run", ""))
        verify = next(step for step in steps if "pr_identity.py verify" in step.get("run", ""))
        assert merge["env"]["VALIDATION_SUBJECT"] == "${{ inputs.subject }}"
        assert '--expected-subject "$VALIDATION_SUBJECT"' in merge["run"]
        assert verify["env"] == {"VALIDATION_SUBJECT": "${{ inputs.subject }}", "RISK_SHA256": "${{ inputs.risk_sha256 }}"}
        assert "--repository candidate" in merge["run"]
        assert "--repository candidate" in verify["run"]
        assert "--identity trusted-risk/identity.json --risk-plan trusted-risk/risk.json" in verify["run"]
        assert steps.index(merge) < steps.index(verify)
        for step in (candidate, trusted, merge, verify):
            assert step["if"] == "${{ github.event_name == 'pull_request_target' || inputs.risk_sha256 != '' }}"
        for step in steps:
            if "run" in step:
                assert "${{ inputs." not in step["run"]
        assert job["defaults"]["run"]["working-directory"] == "candidate"


def test_cloud_capabilities_and_native_artifact_chains():
    workflow = load("demo-cloud-runtime")
    inputs = workflow.get("on", workflow.get(True))["workflow_call"]["inputs"]
    for capability in ("software", "systemd", "lightweight", "resources", "recovery"):
        assert inputs[capability] == {"type": "boolean", "default": True}
    jobs = workflow["jobs"]
    assert jobs["offline"]["strategy"]["matrix"] == {"os": ["ubuntu-latest", "windows-latest"], "python": ["3.13", "3.14"]}
    assert jobs["systemd"]["strategy"]["matrix"] == {"os": ["ubuntu-latest"], "python": ["3.13", "3.14"]}
    for job, flag in {"offline": "software", "systemd": "systemd", "lightweight-mailbox": "lightweight", "lightweight-mailbox-parity": "lightweight", "runtime-reliability": "recovery", "runtime-resources": "resources"}.items():
        assert jobs[job]["if"] == "${{ (github.event_name == 'workflow_dispatch' && inputs.risk_sha256 == '') || inputs." + flag + " }}"
    assert jobs["lightweight-mailbox-parity"]["needs"] == "lightweight-mailbox"
    for job in ("lightweight-mailbox", "runtime-reliability", "runtime-resources"):
        assert jobs[job]["strategy"]["matrix"]["runner"] == ["ubuntu-24.04", "ubuntu-24.04-arm"]
    dr = load("disaster-recovery")["jobs"]
    assert dr["arm64"]["needs"] == "x64"
    export = next(step["run"] for step in dr["x64"]["steps"] if "--revision" in step.get("run", ""))
    assert '--revision "$(git rev-parse HEAD)"' in export
    assert "$GITHUB_SHA" not in export
    assert any(step.get("with", {}).get("name") == "disaster-recovery-x64" for step in dr["arm64"]["steps"])


def evaluate_condition(expression, event, digest, software=False):
    expression = expression.removeprefix("${{ ").removesuffix(" }}")
    expression = expression.replace("github.event_name", repr(event))
    expression = expression.replace("inputs.risk_sha256", repr(digest))
    expression = expression.replace("inputs.software", repr(software))
    return eval(expression.replace("||", "or").replace("&&", "and"), {"__builtins__": {}})


@pytest.mark.parametrize("event,digest,verified", [
    ("schedule", "", False),
    ("push", "", False),
    ("pull_request_target", "", True),
    ("pull_request_target", "digest", True),
    ("workflow_dispatch", "digest", True),
    ("workflow_dispatch", "", False),
])
@pytest.mark.parametrize("name", WORKFLOWS)
def test_full_and_pr_call_bootstrap_selection(name, event, digest, verified):
    for job_name, job in load(name)["jobs"].items():
        if job_name == "lightweight-mailbox-parity":
            continue
        steps = job["steps"]
        merge = next(step for step in steps if "pr_merge_ref.py" in step.get("run", ""))
        default = next(step for step in steps if step.get("uses", "").startswith("actions/checkout@") and "ref" not in step["with"])
        assert evaluate_condition(merge["if"], event, digest) is verified
        assert evaluate_condition(default["if"], event, digest) is not verified


def test_manual_call_honors_capability_selection():
    condition = load("demo-cloud-runtime")["jobs"]["offline"]["if"]
    assert evaluate_condition(condition, "workflow_dispatch", "")
    assert not evaluate_condition(condition, "workflow_dispatch", "digest")
    assert evaluate_condition(condition, "workflow_dispatch", "digest", software=True)
    assert not evaluate_condition(condition, "schedule", "")
    assert evaluate_condition(condition, "schedule", "", software=True)


@pytest.mark.parametrize("name", WORKFLOWS)
def test_candidate_artifact_paths(name):
    for job in load(name)["jobs"].values():
        for step in job["steps"]:
            if step.get("uses", "").startswith("actions/upload-artifact@"):
                assert all(path.startswith(("candidate/", "${{ runner.temp }}")) for path in step["with"]["path"].splitlines())
