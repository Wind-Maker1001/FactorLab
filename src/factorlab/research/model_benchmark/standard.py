"""Frozen standard-model study contract and official fusion orchestration."""
from __future__ import annotations

import json
from pathlib import Path
import numpy as np

PRIMARY_SEED = 20261203
STOCHASTIC_SEEDS = (20261203, 20261204)
FAMILIES = ("Alpha158157", "Alpha360300", "fourfactor")
MODELS = ("factor_score", "ridge", "lightgbm", "xgboost", "mlp", "gru")


def load_protocol(path):
    protocol = json.loads(Path(path).read_text(encoding="utf-8"))
    if protocol["status"] != "IMPLEMENTATION_FROZEN_FINANCIAL_PENDING":
        raise ValueError("Standard study protocol must be frozen")
    if protocol["admission"]["implementation_test"] != "FROZEN_2026_12_04_BEFORE_NEW_TEST_EXECUTION":
        raise ValueError("Implementation Test is not admitted")
    if protocol["preprocessing"]["method"] != "train_mean_population_std":
        raise ValueError("Standard preprocessing must be external p20-01 state")
    if tuple(protocol["seeds"]["stochastic"]) != STOCHASTIC_SEEDS:
        raise ValueError("Unexpected stochastic seed set")
    if protocol["job_matrix"]["total_jobs"] != 84:
        raise ValueError("Unexpected frozen job count")
    return protocol


def raw_float32(values):
    """Materialize feature matrices as float32 before standard computation."""
    return np.asarray(values, dtype=np.float32)


def transformed_float32(values):
    """Make externally fitted standardization output explicit and stable."""
    return np.asarray(values, dtype=np.float32)


def ensemble_definition(*, family: str, method: str):
    """Build the sole fusion API definition; execution uses fuse_predictions."""
    from factorlab.models.ensemble import EnsembleDefinition, EnsembleMember
    if family not in FAMILIES or method not in {"score", "zscore", "rank"}:
        raise ValueError("Unknown standard family or fusion method")
    members = tuple(EnsembleMember(f"{family}-{model}", 0.2) for model in MODELS[1:])
    return EnsembleDefinition(f"{family}-{method}", "p20-r01-v1", members, method,
                              minimum_members=5, minimum_security_coverage=1.0,
                              minimum_cross_section=1, missing_policy="strict")
