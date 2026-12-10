"""Small public summaries and synthetic records; no strategy execution."""

from contextlib import contextmanager
from copy import deepcopy
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import threading

import pytest

from factorlab.console.data import Catalog, ReadOnlyTracker, public, status
from factorlab.console.server import ConsoleServer
from factorlab.experiments import ExperimentTracker

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def catalog(tmp_path):
    projects = []
    payloads = {
        "p6-r01": {
            "real-summary.json": {"status": "RESEARCH_COMPLETED"},
            "REPORT.md": "Synthetic console report",
            "overall.csv": "strategy,mean_return,accounts\nbollinger,0.125,2\ncta,-0.25,2\n",
            "annual.csv": "strategy,year,mean_return\ncta,2018,-0.25\n",
            "account-metrics.csv": "symbol,year,strategy,cumulative_return\nSYNTH.A,2018,rsi,0.5\nSYNTH.B,2018,cta,-0.25\n",
            "leave_one_security_out.csv": "strategy,omitted_symbol\ncta,SYNTH.A\ncta,SYNTH.B\n",
        },
        "p6-d01": {
            "manifest.json": {"status": "PARTIAL", "historical_pit": False, "formal_admission": False},
            "quality.json": {"ready_rows": 12, "rejected_rows": 3, "securities": [
                {"symbol": "SYNTH.A", "intervals": [{"start": "2051-01-02", "end": "2051-01-03"}]}]},
        },
        "p6-e01": {
            "receipt.json": {"status": "BLOCKED", "total_return": None,
                "total_return_status": "TOTAL_RETURN_UNAVAILABLE", "strategies": {
                    "bollinger": {"bounded_gross_entitlement": "0.00000", "total_return_net": None},
                    "dual_ma": {"events": [{"eligible_shares": 0, "actual_received": None}]} }},
            "EVENT_EVIDENCE.csv": "symbol,actual_received\nSYNTH.A,\nSYNTH.B,0\n",
        },
    }
    for identifier, files in payloads.items():
        root = tmp_path / identifier
        root.mkdir()
        for name, value in files.items():
            (root / name).write_text(json.dumps(value) if isinstance(value, dict) else value, encoding="utf-8")
        projects.append(dict(id=identifier, title="Synthetic console", root=identifier, files=list(files)))
    config = tmp_path / "console.json"
    config.write_text(json.dumps(dict(projects=projects, trackers=[])), encoding="utf-8")
    return Catalog(config)


@pytest.fixture
def synthetic(tmp_path):
    root = tmp_path / "tracker"
    tracker = ExperimentTracker(root)
    definition = dict(model="ridge", parameters={"alpha": 1}, factors=[],
                      dataset={"sha256": "b" * 64}, label={"name": "EXCESS_RET5"},
                      windows={"train": None, "validation": None, "test": ["2020-07-01", "2020-08-31"]},
                      walk_forward={"purge_days": 5}, costs={"bps": 10})
    tracker.create_experiment("e1", definition)
    options = dict(code={"commit": "c" * 40, "tree": "d" * 40},
                   environment={"python": "3.13", "API_TOKEN": "do-not-publish"},
                   command=["python", "research.py"], status="SUCCEEDED", qualification="SYNTHETIC",
                   prediction_metrics={"ic": None, "zero": 0},
                   artifacts={"private": {"path": str(tmp_path / "private.txt")}},
                   validation={"sample_hash": "e" * 64, "evaluation": {"minimum_cross_section": 4}},
                   timestamp="2026-11-10T12:00:00+00:00")
    tracker.append_run("e1", "r1", **options)
    options["validation"] = {**options["validation"], "research_status": "PARTIAL"}
    tracker.append_run("e1", "r2", **options)
    other = deepcopy(definition)
    other["costs"] = {"bps": 20}
    tracker.create_experiment("e2", other)
    tracker.append_run("e2", "r3", **options)
    # The console must discover JSON even when the disposable on-disk index is absent.
    tracker.index.unlink()
    config = tmp_path / "console.json"
    config.write_text(json.dumps({"projects": [], "trackers": [{"id": "synthetic", "root": "tracker", "project": "test", "strategy": "demo"}]}))
    return Catalog(config), root


@contextmanager
def running(catalog):
    with ConsoleServer(catalog, 0) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join()


def request(server, path, method="GET", headers=None):
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    connection.request(method, path, headers=headers or {})
    response = connection.getresponse()
    result = response.status, dict(response.getheaders()), response.read()
    connection.close()
    return result


def test_public_views_and_numeric_values(catalog):
    overview = catalog.overview()
    states = {p["id"]: p["status"] for p in overview["projects"]}
    assert states == {"p6-r01": "RESEARCH_COMPLETED", "p6-d01": "PARTIAL", "p6-e01": "BLOCKED"}
    overall = catalog.table("p6-r01:overall.csv", {})
    assert overall["total"] == 2
    bollinger = next(row for row in overall["rows"] if row["strategy"] == "bollinger")
    assert float(bollinger["mean_return"]) == pytest.approx(0.125)
    assert bollinger["accounts"] == "2"
    annual = catalog.table("p6-r01:annual.csv", {"strategy": "cta", "year": "2018"})
    assert annual["total"] == 1
    assert float(annual["rows"][0]["mean_return"]) == pytest.approx(-0.25)
    accounts = catalog.table("p6-r01:account-metrics.csv", {"symbol": "SYNTH.A", "year": "2018", "strategy": "rsi"})
    assert accounts["total"] == 1
    assert float(accounts["rows"][0]["cumulative_return"]) == pytest.approx(0.5)
    page = catalog.table("p6-r01:account-metrics.csv", {}, 1, 1)
    assert page["total"] == 2 and len(page["rows"]) == 1
    assert len(catalog.table("p6-r01:leave_one_security_out.csv", {"strategy": "cta"})["rows"]) == 2


def test_quality_sha_and_no_admission(catalog):
    d = catalog.evidence("p6-d01")
    assert d["quality"]["ready_rows"] == 12
    assert d["quality"]["rejected_rows"] == 3
    assert len(d["quality"]["securities"]) == 1
    assert sum(len(s["intervals"]) for s in d["quality"]["securities"]) == 1
    assert d["manifest_sha256"] == hashlib.sha256(catalog.content("p6-d01:manifest.json")).hexdigest()
    assert d["historical_pit"] is False and d["formal_admission"] is False


@pytest.mark.parametrize('has_manifest', [False, True])
def test_quality_public_projection_preserves_source_hash(tmp_path, has_manifest):
    quality = {'ready_rows': 12, 'nested': {'API_TOKEN': 'synthetic-secret', 'zero': 0,
               'path': 'C:\\private\\input.csv'}, 'source': '/private/input.csv'}
    (tmp_path / 'quality.json').write_text(json.dumps(quality), encoding='utf-8')
    manifest = b'{"status":"PARTIAL","formal_admission":false}'
    if has_manifest:
        (tmp_path / 'manifest.json').write_bytes(manifest)
    config = tmp_path / 'console.json'
    config.write_text(json.dumps({'projects': [{'id': 'p6-d01', 'title': 'Synthetic quality', 'root': '.',
        'files': ['quality.json', 'manifest.json']}], 'trackers': []}), encoding='utf-8')
    view = Catalog(config).evidence('p6-d01')
    assert view['quality'] == {'ready_rows': 12, 'nested': {'API_TOKEN': '[REDACTED]',
                              'zero': 0, 'path': '[LOCAL_PATH]'}, 'source': '[LOCAL_PATH]'}
    assert json.loads((tmp_path / 'quality.json').read_text(encoding='utf-8')) == quality
    if has_manifest:
        assert view['manifest_sha256'] == hashlib.sha256(manifest).hexdigest()
        assert view['formal_admission'] is False
    else:
        assert view['status'] == 'UNKNOWN'


def test_public_redacts_secret_arguments_but_retains_reproduction_values():
    command = ['python', '--seed', '42', '--token', 'secret', '--password=other', 'API_KEY=third']
    assert public(command, redact_paths=False) == [
        'python', '--seed', '42', '--token', '[REDACTED]', '--password=[REDACTED]', 'API_KEY=[REDACTED]']
    assert public({'command': command, 'environment': {'OMP_NUM_THREADS': '2'}},
                  redact_paths=False)['environment'] == {'OMP_NUM_THREADS': '2'}


def test_null_is_not_zero(catalog):
    d = catalog.evidence("p6-e01")
    assert d["total_return"] is None and d["total_return_status"] == "TOTAL_RETURN_UNAVAILABLE"
    rows = d["strategies"]
    assert len(rows) == 2
    assert rows["bollinger"]["bounded_gross_entitlement"] == "0.00000"
    assert rows["bollinger"]["total_return_net"] is None
    assert rows["dual_ma"]["events"][0]["eligible_shares"] == 0
    assert rows["dual_ma"]["events"][0]["actual_received"] is None
    assert len(catalog.table("p6-e01:EVENT_EVIDENCE.csv", {})["rows"]) == 2


def test_readonly_tracker_reuses_queries_compare_and_reproduction(synthetic):
    catalog, root = synthetic
    before = {p.relative_to(root): (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}
    rows = catalog.experiments({})
    assert rows["experiment_count"] == 2 and rows["total"] == 3
    assert catalog.experiments({"project": "test", "model": "ridge", "date": "2026-11-10", "strategy": "demo", "status": "PARTIAL"})["total"] == 2
    assert catalog.experiments({"model": "other"})["total"] == 0
    assert catalog.experiments({"model": "", "execution_status": "", "project": "", "strategy": "", "status": ""})["total"] == 3
    first = next(row for row in rows["rows"] if row["id"] == "r1")
    assert first["status"] == "UNKNOWN" and first["execution_status"] == "SUCCEEDED"
    detail = catalog.detail("synthetic", "r1")
    assert detail["run"]["prediction_metrics"] == {"ic": None, "zero": 0}
    assert detail["run"]["environment"] == {"python": "3.13"}
    assert detail["run"]["command"] == "[LOCAL_COMMAND_REDACTED]"
    assert catalog.experiments({"project": "different"})["experiment_count"] == 0
    assert detail["run"]["artifacts"]["private"]["path"] == "[LOCAL_PATH]"
    assert detail["artifact_verification"].startswith("NOT_RUN")
    assert catalog.compare("synthetic", ["r1", "r2"])["comparable"]
    with pytest.raises(ValueError, match="Incomparable"):
        catalog.compare("synthetic", ["r1", "r3"])
    after = {p.relative_to(root): (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}
    assert after == before and not (root / "index.sqlite3").exists()


@pytest.mark.parametrize("raw,expected", [("SUCCEEDED", "UNKNOWN"), ("anything_COMPLETED", "UNKNOWN"), ("NOT_RUN", "NOT_RUN"), ("SOFTWARE_ACCEPTED", "SOFTWARE_ACCEPTED"), (None, "UNKNOWN")])
def test_status_is_explicit(raw, expected):
    assert status(raw)["status"] == expected


def test_reports_allowlist_and_missing(catalog, tmp_path):
    content, mime = catalog.report("p6-r01:REPORT.md")
    assert "text/plain" in mime and "Synthetic console report" in content.decode()
    with pytest.raises(KeyError):
        catalog.content("../../.env")
    with pytest.raises(ValueError):
        catalog.report("p6-r01:real-summary.json")
    settings = {"projects": [{"id": "empty", "title": "Empty", "root": ".", "files": ["REPORT.md"]}]}
    config = tmp_path / "config.json"
    config.write_text(json.dumps(settings))
    project = Catalog(config).overview()["projects"][0]
    assert project["status"] == "UNKNOWN" and project["missing"] == ["REPORT.md"]


def test_symlink_escape_and_replacement(tmp_path):
    root = tmp_path / "public"
    root.mkdir()
    outside = tmp_path / "private.txt"
    outside.write_text("do not read")
    report = root / "REPORT.md"
    report.write_text("public")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"projects": [{"id": "test", "title": "test", "root": "public", "files": ["REPORT.md"]}]}))
    catalog = Catalog(config)
    report.unlink()
    try:
        report.symlink_to(outside)
    except OSError:
        pytest.skip("Creating symlinks requires Windows Developer Mode or privilege")
    with pytest.raises(ValueError, match="outside"):
        catalog.report("test:REPORT.md")
    with pytest.raises(ValueError, match="outside"):
        Catalog(config)


def test_tracker_symlink_escape(tmp_path):
    root = tmp_path / "tracker"
    (root / "runs").mkdir(parents=True)
    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    try:
        (root / "runs/r1.json").symlink_to(outside)
    except OSError:
        pytest.skip("Creating symlinks requires Windows Developer Mode or privilege")
    with pytest.raises(ValueError, match="outside"):
        ReadOnlyTracker(root)


def test_http_readonly_security_and_assets(catalog):
    with running(catalog) as server:
        assert server.server_address[0] == "127.0.0.1"
        code, headers, body = request(server, "/")
        assert code == 200 and 'lang="zh-CN"' in body.decode()
        assert "default-src 'none'" in headers["Content-Security-Policy"]
        assert headers["X-Content-Type-Options"] == "nosniff"
        for name in ("/app.js", "/style.css", "/api/overview", "/api/evidence?project=p6-r01", "/report?id=p6-r01%3AREPORT.md"):
            assert request(server, name)[0] == 200
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"):
            assert request(server, "/api/overview", method)[0] == 405
        for path in ("/../.env", "/%2e%2e/.git/config", "/report?id=../../.env", "/report?id=C%3A%5CWindows%5Cwin.ini"):
            code, _, body = request(server, path)
            assert code == 404 and str(ROOT).encode() not in body
        for query in ("limit=101", "offset=-1", "limit=2&limit=3", "path=/private", "strategy=cta&secret=1"):
            assert request(server, "/api/table?id=p6-r01%3Aoverall.csv&" + query)[0] == 400
        assert request(server, "/api/overview", headers={"Host": "evil.example"})[0] == 403
        assert request(server, "/api/overview", headers={"Origin": "https://evil.example"})[0] == 403
        assert request(server, "/api/overview", headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
        data = json.loads(request(server, "/api/table?id=p6-r01%3Aannual.csv&strategy=cta&year=2018")[2])
        assert len(data["rows"]) == 1


def test_http_experiment_detail_compare(synthetic):
    catalog, _ = synthetic
    with running(catalog) as server:
        assert request(server, "/api/experiment?store=synthetic&id=r1")[0] == 200
        assert request(server, "/api/compare?store=synthetic&ids=r1,r2")[0] == 200
        code, _, body = request(server, "/api/compare?store=synthetic&ids=r1,r3")
        assert code == 422 and "不可比较" in body.decode()
        assert request(server, "/api/experiment?store=synthetic&id=../outside")[0] == 400


def test_public_redacts_paths_and_nested_credentials():
    assert public({"nested": {"password": "hidden"}, "path": "C:\\private\\file", "zero": 0, "null": None}) == {
        "nested": {"password": "[REDACTED]"}, "path": "[LOCAL_PATH]", "zero": 0, "null": None}
