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
    payloads = {
        "summary.json": {"state": {"value": "LOCAL_READY"}, "metrics": {"count": 2, "zero": 0, "unknown": None},
                         "private": "not selected"},
        "quality.json": {"status": "PARTIAL", "accepted": 12, "API_TOKEN": "hidden"},
        "REPORT.md": "Synthetic console report",
        "overall.csv": """group,value,count
sample-a,0.125,2
sample-b,-0.25,2
""",
        "annual.csv": """group,year,value
sample-b,2051,-0.25
""",
    }
    for name, value in payloads.items():
        (tmp_path / name).write_text(json.dumps(value) if isinstance(value, dict) else value, encoding="utf-8")
    projects = [{"id": "sample-results", "title": "Synthetic results", "root": ".", "category": "results",
                 "files": ["summary.json", "REPORT.md", "overall.csv", "annual.csv", "missing.png"],
                 "status": {"file": "summary.json", "field": ["state", "value"],
                            "mapping": {"LOCAL_READY": "RESEARCH_COMPLETED"}},
                 "evidence": [{"file": "summary.json", "fields": {"metrics": ["metrics"],
                               "absent": ["not", "recorded"]}}]},
                {"id": "sample-quality", "title": "Synthetic quality", "root": ".", "category": "quality",
                 "files": ["quality.json", "missing.json"], "status": {"file": "missing.json"},
                 "evidence": [{"file": "quality.json", "key": "quality", "sha256": "source_sha256"},
                              {"file": "missing.json", "fields": {"certified": ["certified"]},
                               "sha256": "missing_sha256"}]}]
    config = tmp_path / "console.json"
    config.write_text(json.dumps({"projects": projects, "trackers": []}), encoding="utf-8")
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


def test_declarative_views_and_numeric_values(catalog):
    overview = catalog.overview()["projects"]
    assert overview[0]["status"] == "RESEARCH_COMPLETED"
    assert overview[0]["raw_status"] == "LOCAL_READY"
    assert overview[0]["category"] == "results"
    assert overview[0]["missing"] == ["missing.png"]
    assert overview[1]["status"] == "UNKNOWN"
    data = catalog.evidence("sample-results")
    assert data == {"metrics": {"count": 2, "zero": 0, "unknown": None},
                    "absent": None, "status": "LOCAL_READY"}
    rows = catalog.table("sample-results:overall.csv", {"group": "sample-a"})
    assert rows["total"] == 1
    assert float(rows["rows"][0]["value"]) == pytest.approx(0.125)
    assert rows["options"]["group"] == ["sample-a", "sample-b"]
    assert catalog.table("sample-results:overall.csv", {}, 1, 1)["rows"][0]["value"] == "-0.25"


def test_missing_source_preserves_independent_quality_and_original_hash(catalog):
    data = catalog.evidence("sample-quality")
    assert data["status"] == "UNKNOWN"
    assert data["quality"] == {"status": "PARTIAL", "accepted": 12, "API_TOKEN": "[REDACTED]"}
    assert data["certified"] is None and data["missing_sha256"] is None
    assert data["source_sha256"] == hashlib.sha256(catalog.content("sample-quality:quality.json")).hexdigest()
    assert json.loads(catalog.content("sample-quality:quality.json"))["API_TOKEN"] == "hidden"


@pytest.mark.parametrize("source", ["../private.json", "unlisted.json", "REPORT.md"])
def test_projection_cannot_expand_file_allowlist(tmp_path, source):
    config = tmp_path / "console.json"
    config.write_text(json.dumps({"projects": [{"id": "test", "title": "Test", "root": ".",
        "files": ["REPORT.md"], "evidence": [{"file": source}]}]}))
    with pytest.raises(ValueError, match="allowlisted JSON"):
        Catalog(config)


@pytest.mark.parametrize("settings", [
    {"status": {"file": "summary.json", "mapping": {"ready": "UNRECOGNIZED"}}},
    {"status": {"file": "summary.json", "field": "status"}},
    {"evidence": [{"file": "summary.json", "fields": {"value": "path.to.value"}}]},
    {"category": "custom"},
])
def test_invalid_projection_configuration_fails_at_startup(tmp_path, settings):
    config = tmp_path / "console.json"
    config.write_text(json.dumps({"projects": [{"id": "test", "title": "Test", "root": ".",
        "files": ["summary.json"], **settings}]}))
    with pytest.raises(ValueError):
        Catalog(config)


def test_public_redacts_secret_arguments_but_retains_reproduction_values():
    command = ['python', '--seed', '42', '--token', 'secret', '--password=other', 'API_KEY=third']
    assert public(command, redact_paths=False) == [
        'python', '--seed', '42', '--token', '[REDACTED]', '--password=[REDACTED]', 'API_KEY=[REDACTED]']
    assert public({'command': command, 'environment': {'OMP_NUM_THREADS': '2'}},
                  redact_paths=False)['environment'] == {'OMP_NUM_THREADS': '2'}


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
    content, mime = catalog.report("sample-results:REPORT.md")
    assert "text/plain" in mime and "Synthetic console report" in content.decode()
    with pytest.raises(KeyError):
        catalog.content("../../.env")
    with pytest.raises(ValueError):
        catalog.report("sample-results:summary.json")
    settings = {"projects": [{"id": "empty", "title": "Empty", "root": ".", "files": ["absent-report.md"]}]}
    config = tmp_path / "config.json"
    config.write_text(json.dumps(settings))
    project = Catalog(config).overview()["projects"][0]
    assert project["status"] == "UNKNOWN" and project["missing"] == ["absent-report.md"]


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
        for name in ("/app.js", "/style.css", "/api/overview", "/api/evidence?project=sample-results", "/report?id=sample-results%3AREPORT.md"):
            assert request(server, name)[0] == 200
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"):
            assert request(server, "/api/overview", method)[0] == 405
        for path in ("/../.env", "/%2e%2e/.git/config", "/report?id=../../.env", "/report?id=C%3A%5CWindows%5Cwin.ini"):
            code, _, body = request(server, path)
            assert code == 404 and str(ROOT).encode() not in body
        for query in ("limit=101", "offset=-1", "limit=2&limit=3", "path=/private", "group=sample-b&secret=1"):
            assert request(server, "/api/table?id=sample-results%3Aoverall.csv&" + query)[0] == 400
        assert request(server, "/api/overview", headers={"Host": "evil.example"})[0] == 403
        assert request(server, "/api/overview", headers={"Origin": "https://evil.example"})[0] == 403
        assert request(server, "/api/overview", headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
        data = json.loads(request(server, "/api/table?id=sample-results%3Aannual.csv&filter.group=sample-b&filter.year=2051")[2])
        assert len(data["rows"]) == 1


def test_http_csv_control_named_columns_and_combined_pagination(tmp_path):
    from urllib.parse import urlencode

    (tmp_path / "rows.csv").write_text(
        "id,offset,limit,group\na,first,small,x\na,first,small,x\n"
        "b,second,large,x\na,first,small,y\n", encoding="utf-8")
    config = tmp_path / "console.json"
    config.write_text(json.dumps({"projects": [{"id": "test", "title": "Synthetic",
        "root": ".", "files": ["rows.csv"]}]}), encoding="utf-8")
    with running(Catalog(config)) as server:
        base = {"id": "test:rows.csv"}
        for column, value, count in (("id", "a", 3), ("offset", "first", 3),
                                     ("limit", "large", 1), ("group", "y", 1)):
            code, _, body = request(server, "/api/table?" + urlencode({
                **base, "filter." + column: value}))
            assert code == 200
            result = json.loads(body)
            assert result["total"] == count
            assert all(row[column] == value for row in result["rows"])
        code, _, body = request(server, "/api/table?" + urlencode({**base,
            "filter.id": "a", "filter.offset": "first", "filter.limit": "small",
            "filter.group": "x", "offset": 1, "limit": 1}))
        result = json.loads(body)
        assert code == 200 and result["total"] == 2
        assert result["offset"] == 1 and result["limit"] == 1
        assert result["rows"] == [{"id": "a", "offset": "first", "limit": "small", "group": "x"}]
        for query in ("filter.unknown=x", "filter.=x", "group=x", "secret=x",
                      "filter.id=a&filter.id=b", "id=other", "offset=0&offset=1",
                      "limit=1&limit=2", "offset=-1", "limit=0", "limit=101", "offset=bad"):
            assert request(server, "/api/table?" + urlencode(base) + "&" + query)[0] == 400
        assert request(server, "/api/table?id=../../private.csv&filter.id=a")[0] == 404
        assert request(server, "/api/table?" + urlencode(base), "POST")[0] == 405
        code, _, body = request(server, "/app.js")
        assert code == 200 and b'selected["filter." + key] = v' in body


def test_wide_csv_browser_and_request_boundary(tmp_path):
    import csv
    import subprocess
    from urllib.parse import urlencode

    columns = ["id", "offset", "limit", "", "a &+=中文", "filter.id", "__proto__"] + [f"column-{i}" for i in range(16)]
    value = "a &+=中文"
    with (tmp_path / "rows.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(columns)
        writer.writerows([[value] * len(columns)] * 30)
        writer.writerow([""] * len(columns))
    config = tmp_path / "console.json"
    config.write_text(json.dumps({"projects": [{"id": "wide", "title": "Synthetic wide CSV",
        "root": ".", "files": ["rows.csv"]}]}), encoding="utf-8")
    with running(Catalog(config)) as server:
        base = {"id": "wide:rows.csv", "offset": 1, "limit": 2}
        selected = {"filter." + key: value for key in columns[:17]}
        code, _, body = request(server, "/api/table?" + urlencode({**base, **selected}))
        result = json.loads(body)
        assert code == 200 and result["max_filters"] == 17
        assert result["total"] == 30 and len(result["rows"]) == 2
        assert result["offset"] == 1 and len(result["columns"]) == 23
        for parameters in ({**base, **selected, "filter." + columns[17]: value},
                           {"id": base["id"], **selected, "filter." + columns[17]: value}):
            assert request(server, "/api/table?" + urlencode(parameters))[0] == 400
        for suffix in ("filter.unknown=", "filter.id=x&filter.id=", "extra=", "filter.unknown=x"):
            assert request(server, "/api/table?" + urlencode(base) + "&" + suffix)[0] == 400
        code, _, body = request(server, "/api/table?" + urlencode({**base, "filter.id": ""}))
        assert code == 200 and json.loads(body)["total"] == 31
        completed = subprocess.run(["node", str(Path(__file__).with_name("console_csv_filters.cjs")),
            str(ROOT / "src/factorlab/console/static/app.js"), f"http://127.0.0.1:{server.server_port}"],
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        assert completed.returncode == 0, completed.stdout + completed.stderr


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


def test_bundled_default_is_independent_synthetic_data():
    from importlib.resources import files
    bundled = Catalog(files("factorlab.console").joinpath("example", "console.json"))
    overview = bundled.overview()
    assert len(overview["projects"]) == 3
    assert all("SYNTHETIC" in project["description"] for project in overview["projects"])
    assert bundled.evidence("synthetic-results")["qualification"] == "SYNTHETIC"
    assert bundled.evidence("synthetic-evidence") == {"observation": None, "status": "UNKNOWN"}
    rows = bundled.table("synthetic-results:observations.csv", {})["rows"]
    assert rows[0]["unmeasured_value"] is None
    assert rows[1]["unmeasured_value"] == "0"
    configured = Catalog(ROOT / "configs/console/public-research.json")
    assert configured.overview() == overview
