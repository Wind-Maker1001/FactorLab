from dataclasses import replace

import numpy as np
import pytest

from examples.research.structured_risk_synthetic import study_arguments
from factorlab.experiments.structured_risk_study import ARMS, compare_risk_models


def test_five_risk_arms_through_existing_account_and_p19():
    result = compare_risk_models(**study_arguments())
    assert result["status"] == "ENGINEERING_ONLY"
    assert not result["failures"]
    assert set(result["summary"].arm) == set(ARMS)
    assert all(candidate["status"] == "COMPLETED" for candidate in result["search"].candidates)
    assert result["summary"].costs.gt(0).all()
    assert result["summary"].gross_security_turnover.gt(0).all()
    for arm, account in result["executions"].items():
        assert (account.trades.signal_date < account.trades.execution_date).all()
        assert all(all(r["checks"].values()) for r in result["decisions"][arm])
        first, second = result["decisions"][arm][:2]
        assert first["actual_weights"] == {}
        assert second["actual_weights"] != first["target_weights"]
    assert len(result["paired"]) == 4
    for comparison in result["paired"]:
        assert comparison["stationary"]["method"] == "stationary_bootstrap"
        if comparison["status"] == "OK":
            assert comparison["holm_hac_p_value"] >= comparison["hac_p_value"]
        else:
            assert comparison["status"] == "DEGENERATE_VARIANCE"
            assert np.isnan(comparison["holm_hac_p_value"])


def test_data_gaps_block_historical_execution():
    kwargs = study_arguments()
    kwargs.update(source_kind="QUALIFIED_HISTORICAL",
                  engine_factory=lambda: pytest.fail("must not execute unqualified data"))
    result = compare_risk_models(**kwargs)
    assert result["status"] == "DATA_LIMITED"


def test_failed_arms_remain_in_search_family_without_fallback():
    kwargs = study_arguments()
    kwargs["optimizer_config"] = replace(kwargs["optimizer_config"], turnover_limit=.1)
    result = compare_risk_models(**kwargs)
    assert set(result["failures"]) == set(ARMS)
    assert not result["executions"]
    assert result["summary"].empty
    assert all(candidate["status"] == "FAILED" for candidate in result["search"].candidates)
    assert len(result["paired"]) == 4
    assert all(row["status"] == "NOT_COMPUTABLE" for row in result["paired"])


def test_later_returns_do_not_change_earlier_decisions():
    kwargs = study_arguments()
    original = compare_risk_models(**kwargs)
    changed_returns = kwargs["returns"].copy()
    cutoff = sorted(kwargs["inputs"])[3]
    changed_returns.loc[changed_returns.index > cutoff] *= 3
    changed = compare_risk_models(**{**kwargs, "returns": changed_returns})
    for arm in ARMS:
        original_receipts = [r for r in original["decisions"][arm] if r["date"] <= cutoff]
        changed_receipts = [r for r in changed["decisions"][arm] if r["date"] <= cutoff]
        assert original_receipts == changed_receipts
