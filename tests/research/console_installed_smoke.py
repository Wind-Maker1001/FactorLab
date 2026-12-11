"""Run with the clean wheel environment's python -I, outside the source tree."""

from http.client import HTTPConnection
from importlib.resources import files
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def request(port, path, method="GET"):
    connection = HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request(method, path)
    response = connection.getresponse()
    code, body = response.status, response.read()
    connection.close()
    return code, body


def smoke(arguments, cwd):
    process = subprocess.Popen(
        [sys.executable, "-I", "-m", "factorlab.console", "--port", "0", *arguments],
        cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        ready = process.stdout.readline().strip()
        assert ready.startswith("FactorLab Research Console: http://127.0.0.1:"), ready
        port = int(ready.rsplit(":", 1)[1])
        for path in ("/", "/app.js", "/style.css"):
            assert request(port, path)[0] == 200, path
        code, body = request(port, "/api/overview")
        assert code == 200
        overview = json.loads(body)
        assert len(overview["projects"]) == 3
        assert all("SYNTHETIC" in project["description"] for project in overview["projects"])
        for identifier in ("synthetic-results", "synthetic-quality", "synthetic-evidence"):
            assert request(port, "/api/evidence?project=" + identifier)[0] == 200
        assert json.loads(request(port, "/api/evidence?project=synthetic-evidence")[1])["status"] == "UNKNOWN"
        assert request(port, "/api/table?id=synthetic-results:observations.csv&filter.group=sample-a")[0] == 200
        assert request(port, "/report?id=synthetic-results:README.md")[0] == 200
        assert request(port, "/api/overview", "POST")[0] == 405
        return overview
    finally:
        process.terminate()
        process.communicate(timeout=10)


def main():
    import factorlab.console

    package = Path(factorlab.console.__file__).resolve()
    assert package.is_relative_to(Path(sys.prefix).resolve()), package
    assert not any(name == "factorlab_research" for name in sys.modules)
    with tempfile.TemporaryDirectory(prefix="factorlab-console-install-") as directory:
        default = smoke([], directory)
        example = files("factorlab.console").joinpath("example")
        settings = json.loads(example.joinpath("console.json").read_text(encoding="utf-8"))
        for project in settings["projects"]:
            project["root"] = str(example)
        config = Path(directory) / "external.json"
        config.write_text(json.dumps(settings), encoding="utf-8")
        assert smoke(["--config", str(config)], directory) == default
    print("Installed wheel: default and external Console HTTP smoke passed (isolated Python, synthetic data).")


if __name__ == "__main__":
    main()
