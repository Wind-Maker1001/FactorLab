"""Causal identification and production replay for synthetic regime diagnostics."""
import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

_PATH = Path(__file__).resolve().parents[2] / "tools/research/validate_regime_optimization.py"
_SPEC = importlib.util.spec_from_file_location("validate_regime_optimization", _PATH)
validation = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(validation)


def test_classifier_and_registered_targets_are_causal_under_future_mutation():
    close = validation.synthetic_close(17, True)
    classifier, states, targets = validation.prepare(close)
    changed = close.copy()
    changed.iloc[2 * validation.SPLIT:] *= np.exp(np.linspace(0, 2, validation.SPLIT))
    changed_classifier, changed_states, changed_targets = validation.prepare(changed)
    assert classifier == changed_classifier
    pd.testing.assert_frame_equal(states.iloc[:2 * validation.SPLIT],
                                  changed_states.iloc[:2 * validation.SPLIT])
    for identifier in targets:
        pd.testing.assert_frame_equal(targets[identifier].iloc[:2 * validation.SPLIT],
                                      changed_targets[identifier].iloc[:2 * validation.SPLIT])
    latent_up = (np.arange(len(close)) // 120) % 2 == 0
    stable = np.arange(len(close)) % 120 > 48
    identified = states["trend"].to_numpy()
    assert (identified[stable & latent_up] == "UP").mean() > .65
    assert (identified[stable & ~latent_up] == "DOWN").mean() > .65
    assert (identified[stable & latent_up] == "DOWN").mean() < .05
    assert (identified[stable & ~latent_up] == "UP").mean() < .05


def test_negative_runs_and_ties_remain_in_uncertainty_summary():
    summary = validation.summarize([{"paired_mean_improvement": value} for value in (-.02, 0, .01)])
    assert summary["repetitions"] == 3
    assert summary["negative_improvement_count"] == 1
    assert summary["zero_improvement_count"] == 1
    assert summary["positive_improvement_fraction"] == pytest.approx(1 / 3)
    assert summary["mean_normal_95_interval"][0] < 0 < summary["mean_normal_95_interval"][1]
    assert validation.NULL_REPETITIONS == 100
    assert validation.POSITIVE_REPETITIONS == 20


def test_one_seed_uses_frozen_selection_and_real_execution_without_rescue():
    result = validation.run_repetition(10000, True)
    assert result["seed"] == 10000
    assert result["selected_fixed"] in ("dual_ma_24_168", "CASH")
    assert len(result["validation_candidates"]) == 8
    assert all(record["status"] == "COMPLETED" for record in result["validation_candidates"])
    assert len(result["paired_daily_improvements"]) == 30
    assert result["paired_mean_improvement"] == pytest.approx(np.mean(result["paired_daily_improvements"]))
