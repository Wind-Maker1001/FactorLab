"""Compare trusted presets with serialized real-Qlib oracle outputs."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.factors.standard import compute


def compare(path):
    oracle = np.load(path)
    frame = pd.DataFrame(oracle["input"], columns=oracle["input_columns"])
    frame["symbol"] = np.tile(oracle["symbols"], len(oracle["dates"]))
    frame["date"] = np.repeat(oracle["dates"], len(oracle["symbols"]))
    report = {}
    for preset in ("Alpha158", "Alpha360"):
        actual = compute(frame, preset=preset)
        expected = oracle[preset]
        assert list(actual) == list(oracle[preset+"_columns"])
        columns = {}
        for i, name in enumerate(actual):
            a, b = actual.iloc[:, i].to_numpy(), expected[:, i]
            finite = np.isfinite(a) & np.isfinite(b)
            error = np.abs(a[finite]-b[finite])
            provider_a, provider_b = a.astype(np.float32), b.astype(np.float32)
            provider_finite = np.isfinite(provider_a) & np.isfinite(provider_b)
            actual_finite = np.isfinite(a).reshape(len(oracle["dates"]), len(oracle["symbols"]))
            expected_finite = np.isfinite(b).reshape(actual_finite.shape)
            first_actual = [int(np.flatnonzero(valid)[0]) if valid.any() else None for valid in actual_finite.T]
            first_expected = [int(np.flatnonzero(valid)[0]) if valid.any() else None for valid in expected_finite.T]
            columns[name] = {
                "first_finite_session_actual": first_actual,
                "first_finite_session_reference": first_expected,
                "provider_float32_outside_tolerance": int(np.count_nonzero(
                    ~np.isclose(provider_a, provider_b, rtol=1e-6, atol=1e-8, equal_nan=True))),
                "provider_float32_max_abs_error": float(np.abs(
                    provider_a[provider_finite] - provider_b[provider_finite]).max(initial=0)),
                "nan_mask_mismatch": int(np.count_nonzero(np.isnan(a) != np.isnan(b))),
                "posinf_mask_mismatch": int(np.count_nonzero(np.isposinf(a) != np.isposinf(b))),
                "neginf_mask_mismatch": int(np.count_nonzero(np.isneginf(a) != np.isneginf(b))),
                "max_abs_error": float(error.max(initial=0)),
                "max_relative_error": float((error/np.maximum(np.abs(b[finite]), 1e-12)).max(initial=0)),
                "outside_tolerance": int(np.count_nonzero(~np.isclose(a, b, rtol=1e-6, atol=1e-8, equal_nan=True))),
            }
        report[preset] = columns
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("oracles", nargs="+", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = {p.name: compare(p) for p in args.oracles}
    rendered = json.dumps(report, indent=2, allow_nan=False)
    if args.output: args.output.write_text(rendered+"\n", encoding="utf-8")
    else: print(rendered)


if __name__ == "__main__": main()
