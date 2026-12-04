"""Separate-interpreter Yahoo audit: prepare (FL), oracle (Qlib), compare (FL)."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def prepare(args):
    import numpy as np
    import pandas as pd
    sys.path.insert(0, str(ROOT / "src"))
    from factorlab.research.model_benchmark.standard_audit import SUBSETS, support_metadata
    source = json.loads((args.source / "source.json").read_text())
    symbols = [s for s in source["fixed_symbols"] if s != source["benchmark"]]
    frames = {}
    for symbol in source["fixed_symbols"]:
        raw = (args.source / "raw" / (symbol + ".json")).read_bytes()
        if hashlib.sha256(raw).hexdigest() != source["symbols"][symbol]["sha256"]:
            raise ValueError("Receipt mismatch: " + symbol)
        payload = json.loads(raw)["chart"]["result"][0]
        quote = payload["indicators"]["quote"][0]
        close = np.asarray(quote["close"], dtype=float)
        ratio = np.asarray(payload["indicators"]["adjclose"][0]["adjclose"], dtype=float) / close
        dates = pd.to_datetime(payload["timestamp"], unit="s", utc=True).tz_convert("America/New_York").tz_localize(None).normalize()
        frames[symbol] = pd.DataFrame({f: np.asarray(quote[f], dtype=float) * (1 if f == "volume" else ratio)
                                       for f in ("open", "high", "low", "close", "volume")}, index=dates)
    dates = frames[source["benchmark"]].index
    values = np.stack([frames[s].reindex(dates).to_numpy() for s in symbols], axis=1)
    args.output.mkdir(parents=True, exist_ok=False)
    np.savez_compressed(args.output / "inputs.npz", values=values, dates=dates.to_numpy(), symbols=symbols,
                        fields=["open", "high", "low", "close", "volume"])
    provider = args.output / "provider"
    (provider / "calendars").mkdir(parents=True)
    (provider / "calendars" / "day.txt").write_text("\n".join(dates.strftime("%Y-%m-%d")) + "\n")
    (provider / "instruments").mkdir()
    (provider / "instruments" / "all.txt").write_text("\n".join(f"{s}\t{dates[0]:%Y-%m-%d}\t{dates[-1]:%Y-%m-%d}" for s in symbols) + "\n")
    for j, symbol in enumerate(symbols):
        folder = provider / "features" / symbol.lower()
        folder.mkdir(parents=True)
        for k, field in enumerate(("open", "high", "low", "close", "volume")):
            np.concatenate(([0], values[:, j, k])).astype("<f4").tofile(folder / (field + ".day.bin"))
    (args.output / "support.json").write_text(json.dumps({s: support_metadata(s) for s in SUBSETS}, indent=2))
    (args.output / "source.json").write_text(json.dumps(source, indent=2))
    print(json.dumps({"sessions": len(dates), "symbols": len(symbols), "output": str(args.output)}))


def oracle(args):
    import numpy as np
    old = load_module("p20_oracle", ROOT / "tools/validation/p20_01_qlib_oracle.py")
    qlib, wrapper, provider_type, loaders = old.reference(args.qlib_source)
    qlib.init(provider_uri=str(args.output / "provider"), region="us", expression_cache=None, dataset_cache=None)
    from qlib.data.data import LocalFeatureProvider
    from qlib.data.cache import H
    wrapper.register(LocalFeatureProvider())
    data = np.load(args.output / "inputs.npz")
    n, m, _ = data["values"].shape
    arrays = {}
    for loader in loaders:
        expressions, names = loader.get_feature_config()
        selected = [(e, name) for e, name in zip(expressions, names) if "$vwap" not in e]
        result = np.empty((n, m, len(selected)))
        provider = provider_type()
        H["f"].clear()
        for j, symbol in enumerate(data["symbols"]):
            for k, (expression, _) in enumerate(selected):
                result[:, j, k] = provider.get_expression_instance(expression).load(str(symbol), 0, n-1, "day").reindex(range(n)).to_numpy()
        preset = loader.__name__.removesuffix("DL")
        arrays[preset] = result.reshape(n*m, -1)
        arrays[preset + "_columns"] = np.asarray([name for _, name in selected])
    np.savez_compressed(args.output / "oracle.npz", **arrays)
    (args.output / "oracle_metadata.json").write_text(json.dumps({"qlib_version": qlib.__version__, "source": str(args.qlib_source), "provider": "LocalFeatureProvider frozen little-endian float32 binary", "mechanism": str(ROOT / "tools/validation/p20_01_qlib_oracle.py"), "evaluation": "loader expressions via Expression.load, no output cast or processors"}, indent=2))
    print("Qlib oracle saved")


def compare(args):
    import numpy as np
    import pandas as pd
    sys.path.insert(0, str(ROOT / "src"))
    from factorlab.factors.standard import compute
    from factorlab.research.model_benchmark.standard_audit import SUBSETS, definitions, differential
    data = np.load(args.output / "inputs.npz")
    oracle_data = np.load(args.output / "oracle.npz")
    values = data["values"]
    results = {}
    for subset, preset in SUBSETS.items():
        names = [d.name for d in definitions(subset)]
        if names != list(oracle_data[preset + "_columns"]):
            raise ValueError("Oracle feature order differs")
        frames = {}
        for dtype in ("float64", "float32"):
            panel = pd.DataFrame(values.astype(dtype).reshape(-1, values.shape[2]), columns=data["fields"])
            panel["date"] = np.repeat(data["dates"], len(data["symbols"]))
            panel["symbol"] = np.tile(data["symbols"], len(data["dates"]))
            frames[dtype] = compute(panel, names, preset=preset).to_numpy()
        results[subset] = {"fl64_vs_qlib_provider32": differential(frames["float64"], oracle_data[preset], names),
                           "fl32_vs_qlib_provider32": differential(frames["float32"], oracle_data[preset], names),
                           "fl64_vs_fl32_representation": differential(frames["float64"], frames["float32"], names)}
    (args.output / "diffs.json").write_text(json.dumps(results, indent=2, allow_nan=False))
    print(json.dumps({s: {comparison: {"features_outside_tolerance": sum(r["outside_tolerance"] > 0 for r in rows), "finite_mask_mismatches": sum(r["finite_mask_mismatch"] for r in rows)} for comparison, rows in comparisons.items()} for s, comparisons in results.items()}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "oracle", "compare"))
    parser.add_argument("--source", type=Path, default=Path("E:/QlibData/us/daily/yahoo-2018-2025-r08"))
    parser.add_argument("--output", type=Path, default=Path("D:/Code/FactorLab-local/p20-r01-standard-audit-v1"))
    parser.add_argument("--qlib-source", type=Path, default=Path("D:/Code/qlib/src"))
    args = parser.parse_args()
    globals()[args.phase](args)


if __name__ == "__main__":
    main()
