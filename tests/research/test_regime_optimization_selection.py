"""Synthetic replay counterexamples for predeclared regime selection."""
from dataclasses import FrozenInstanceError

import numpy as np
import pandas as pd
import pytest

from factorlab.research.regime_optimization import (
    FrozenFoldPolicy, ParameterMapping, ResearchFold, SelectionError,
    parameter_mappings, select_candidates, validate_folds,
)


def choose(candidates, callback, **kwargs):
    return select_candidates(candidates, callback, search_id="synthetic", scope="trend",
                             window_id="validation", source_receipts={"input": "receipt"}, **kwargs)


def test_fallback_and_immutable_policy_arms():
    mapping = ParameterMapping(("u", "d", "r"), "fixed", .8, .4)
    assert mapping.resolve("UP", "HIGH") == ("u", .4)
    assert mapping.resolve("DOWN", "LOW") == ("d", .8)
    assert mapping.resolve("UNKNOWN", "HIGH") == ("fixed", 1.)
    assert mapping.resolve("UP", "UNKNOWN") == ("fixed", 1.)
    with pytest.raises(FrozenInstanceError):
        mapping.fallback_id = "changed"
    policy = FrozenFoldPolicy(fold(), object(), "fixed", ("u", "d", "r"), .4)
    assert policy.mapping("A").resolve("UP", "HIGH") == ("fixed", 1.)
    assert policy.mapping("B").resolve("UP", "HIGH") == ("u", 1.)
    assert policy.mapping("C").resolve("UP", "HIGH") == ("fixed", .4)
    assert policy.mapping("D").resolve("UP", "HIGH") == ("u", .4)


def fold(**overrides):
    values = dict(fold_id="f1", train_start="2020-01-01T00:15Z", train_end="2020-02-01T00:00Z",
                  validation_start="2020-02-01T00:00Z", validation_end="2020-03-01T00:00Z",
                  test_start="2020-03-01T00:00Z", test_end="2020-04-01T00:00Z")
    values.update(overrides)
    return ResearchFold(**values)


def test_explicit_fold_bounds_are_not_normalized_and_test_windows_disjoint():
    first = fold()
    assert first.train_start.minute == 15
    assert validate_folds([first]) == (first,)
    with pytest.raises(ValueError, match="disjoint"):
        validate_folds([first, fold(fold_id="f2")])
    with pytest.raises(ValueError, match="UTC"):
        fold(train_start="2020-01-01")
    with pytest.raises(ValueError, match="ordered"):
        fold(validation_start="2020-01-15T00:00Z")


def test_support_is_fixed_before_enumeration_without_policy_deduplication():
    mappings = parameter_mappings(("a", "b", "c"), "a",
                                 {"UP": 8, "DOWN": 2, "RANGE": 8}, 3)
    assert len(mappings) == 27
    assert all(mapping.trend_mapping[1] == "a" for mapping in mappings.values())
    assert len(set(mappings.values())) == 9
    assert len(parameter_mappings(("a", "b", "c"), "a",
                                 {"UP": 8, "DOWN": 8, "RANGE": 8}, 3)) == 27


def test_full_sequence_replay_beats_state_sliced_mean_and_ignores_future():
    dates = pd.date_range("2020-02-01", periods=6, tz="UTC")
    states = ("UP", "DOWN") * 3
    payoffs = {"a": np.array([.02, .0] * 3), "b": np.array([.0, .02] * 3)}
    future_test = np.array([100., -100.])
    candidates = {"switch": ParameterMapping(("a", "b", "a"), "a"),
                  "fixed": ParameterMapping(("a", "a", "a"), "a")}

    def replay(mapping):
        previous = "a"
        returns = []
        for i, state in enumerate(states):
            candidate, _ = mapping.resolve(state, "LOW")
            returns.append(payoffs[candidate][i] - (.03 if candidate != previous else 0.))
            previous = candidate
        return pd.Series(returns, index=dates)

    assert np.mean([payoffs["a"][0], payoffs["b"][1]]) > payoffs["a"].mean()
    selection = choose(candidates, replay)
    assert selection.selected_id == "fixed"
    expected = selection.returns.copy()
    future_test[:] = -999.
    assert choose(candidates, replay).selected == selection.selected
    pd.testing.assert_frame_equal(selection.returns, expected)


def test_failed_trials_calendar_and_metrics_are_preserved_and_ties_use_order():
    dates = pd.date_range("2020-02-01", periods=3)
    candidates = {name: ParameterMapping((name,) * 3, name)
                  for name in ("failed", "first", "missing", "second", "calendar")}

    def replay(mapping):
        name = mapping.fallback_id
        if name == "failed":
            raise RuntimeError("replay unavailable")
        if name == "calendar":
            return pd.Series([1., 1.], index=dates[:2])
        result = pd.Series([.1, np.nan if name == "missing" else .1, .1], index=dates)
        result.attrs = {"turnover": .2, "exposure": .8}
        return result

    selected = choose(candidates, replay)
    assert selected.selected_id == "first"
    assert selected.returns.columns.tolist() == list(candidates)
    assert selected.returns.index.equals(dates)
    assert selected.returns["failed"].isna().all()
    assert np.isnan(selected.returns.loc[dates[1], "missing"])
    records = {record["candidate_id"]: record for record in selected.search.candidates}
    assert records["failed"]["status"] == records["missing"]["status"] == "FAILED"
    assert records["calendar"]["status"] == "FAILED"
    assert records["first"]["metrics"] == {"turnover": .2, "exposure": .8}
    assert selected.search.source_receipts == {"input": "receipt"}


def test_no_valid_candidates_exposes_attempted_ledger():
    candidates = {"bad": ParameterMapping(("a",) * 3, "a")}
    with pytest.raises(SelectionError) as raised:
        choose(candidates, lambda _: pd.Series([np.nan], index=pd.date_range("2020-01-01", periods=1)))
    assert raised.value.search.candidates[0]["status"] == "FAILED"
    assert raised.value.returns.columns.tolist() == ["bad"]
