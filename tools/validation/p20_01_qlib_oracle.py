"""Isolated Qlib 0.9.7 oracle; run with the reference environment's python -I.

Example (no Qlib dependency is added to FactorLab)::

    D:/Code/qlib/.venv/Scripts/python.exe -I tools/validation/p20_01_qlib_oracle.py \
        --qlib-source D:/Code/qlib/src --output local-artifacts/qlib-oracle

NPZ arrays contain session-major, symbol-minor rows and loader-ordered columns.
Missing observations are NaN on the shared session calendar, not removed rows.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import platform
import sys
import types


def reference(source: Path):
    import qlib

    if qlib.__version__ != "0.9.7":
        raise RuntimeError(f"Expected Qlib 0.9.7, found {qlib.__version__}")
    installed = Path(qlib.__file__).parent
    # Use the checked-out Python implementation and existing ABI-compatible extensions.
    compiled = types.ModuleType("qlib.data._libs")
    compiled.__path__ = [str(installed / "data" / "_libs")]
    sys.modules[compiled.__name__] = compiled
    qlib.__path__.insert(0, str(source / "qlib"))
    from qlib.config import C
    from qlib.data.ops import register_all_ops
    from qlib.data.data import FeatureD, LocalExpressionProvider
    from qlib.contrib.data.loader import Alpha158DL, Alpha360DL

    register_all_ops(C)
    return qlib, FeatureD, LocalExpressionProvider, (Alpha158DL, Alpha360DL)


def inputs(dtype):
    import numpy as np
    import pandas as pd

    rng = np.random.default_rng(2001097)
    dates = pd.bdate_range("2020-01-02", periods=150)
    symbols = ["TREND", "GAPS", "ZERO", "CONSTANT", "NEAR_CONSTANT"]
    fields = ["open", "high", "low", "close", "vwap", "volume"]
    values = np.empty((150, len(symbols), len(fields)), dtype=dtype)
    for j, symbol in enumerate(symbols):
        close = 30 + j * 13 + np.cumsum(rng.normal(0.07, 0.5, 150))
        opening = close + rng.normal(0, 0.2, 150)
        high = np.maximum(close, opening) + rng.uniform(0.01, 0.8, 150)
        low = np.minimum(close, opening) - rng.uniform(0.01, 0.8, 150)
        volume = rng.integers(10, 100000, 150).astype(float)
        if symbol in {"CONSTANT", "NEAR_CONSTANT"}:
            close[:] = 64
            if symbol == "NEAR_CONSTANT":
                close += np.sin(np.arange(150)) * 1e-7
            opening = close.copy()
            high = close.copy()
            low = close.copy()
            volume[:] = 1000
        values[:, j] = np.column_stack((opening, high, low, close, (high + low + close) / 3, volume))
    values[[0, 3, 4, 27, 60, 61, 110], 1, :] = np.nan
    values[42, 1, 3] = np.nan
    values[[2, 3, 45, 46, 95], 2, 5] = 0
    values[72, 2, :5] = 0
    values[80:85, 2, 5] = 0
    return dates, symbols, fields, values


def generate(source: Path, output: Path):
    import numpy as np
    import pandas as pd

    qlib, feature_wrapper, provider_type, loaders = reference(source)
    from qlib.data.cache import H
    import qlib.data.ops as ops
    import qlib.contrib.data.loader as loader_module
    import qlib.data._libs.rolling as rolling

    output.mkdir(parents=True, exist_ok=False)
    metadata = {
        "qlib_version": qlib.__version__,
        "python": platform.python_version(),
        "numpy": np.__version__,
        "pandas": pd.__version__,
        "source": str(source.resolve()),
        "operator_module": ops.__file__,
        "loader_module": loader_module.__file__,
        "compiled_rolling_module": rolling.__file__,
        "seed": 2001097,
        "sessions": 150,
        "row_order": "session-major, symbol-minor",
        "gap_semantics": "NaN observations on shared session calendar",
        "evaluation": "Qlib loader expressions and Expression.load; no processors or output float32 cast",
        "scenarios": {},
    }
    for dtype in ("float32", "float64"):
        dates, symbols, fields, values = inputs(dtype)
        H["f"].clear()

        class MemoryFeatures:
            def feature(self, instrument, field, start_index, end_index, freq):
                series = pd.Series(values[:, symbols.index(instrument), fields.index(field.removeprefix("$"))])
                return series.loc[max(0, start_index):min(149, end_index)].copy()

        feature_wrapper.register(MemoryFeatures())
        provider = provider_type()
        arrays = {
            "input": values.reshape(-1, len(fields)),
            "input_columns": np.asarray(fields),
            "dates": dates.to_numpy(dtype="datetime64[ns]"),
            "symbols": np.asarray(symbols),
        }
        scenario = {}
        for loader in loaders:
            expressions, names = loader.get_feature_config()
            preset = loader.__name__.removesuffix("DL")
            result = np.empty((150, len(symbols), len(names)), dtype=np.float64)
            for j, symbol in enumerate(symbols):
                for k, expression in enumerate(expressions):
                    node = provider.get_expression_instance(expression)
                    result[:, j, k] = node.load(symbol, 0, 149, "day").reindex(range(150)).to_numpy()
            arrays[preset] = result.reshape(-1, len(names))
            arrays[preset + "_columns"] = np.asarray(names)
            scenario[preset] = {"names": names, "expressions": expressions, "shape": list(arrays[preset].shape)}
        np.savez_compressed(output / f"{dtype}.npz", **arrays)
        metadata["scenarios"][dtype] = scenario
    (output / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(output.resolve()), "scenarios": list(metadata["scenarios"])}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qlib-source", type=Path, default=Path("D:/Code/qlib/src"))
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    sys.dont_write_bytecode = True
    generate(args.qlib_source, args.output)


if __name__ == "__main__":
    main()
