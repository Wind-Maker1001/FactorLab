"""Start the local read-only console: python -m factorlab.console --config PATH."""

import argparse
from importlib.resources import as_file, files

from factorlab.console.data import Catalog
from factorlab.console.server import ConsoleServer


def main():
    parser = argparse.ArgumentParser(description="FactorLab local read-only research console")
    parser.add_argument("--config", help="External local JSON configuration; default: bundled synthetic example")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with as_file(files("factorlab.console").joinpath("example")) as example, \
            ConsoleServer(Catalog(args.config or example / "console.json"), args.port) as server:
        print(f"FactorLab Research Console: http://127.0.0.1:{server.server_port}", flush=True)
        print("NO LIVE MONEY / PIT_UNVERIFIED / HFQ_UNVERIFIED / FORMAL_ADMISSION_BLOCKED", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
