"""Forward consumes the verified dataset boundary once per invocation."""
from collections import Counter

import pandas as pd
import pytest

from factorlab.application import forward_workflow, market_inputs
from tests.research.test_cli_phase2 import _Run, _config, _inputs, _write_verified_inputs


pytestmark = pytest.mark.usefixtures('synthetic_cli_admission')


def test_forward_dataset_admission_once_per_call(tmp_path, monkeypatch):
    dates, dataset, _, benchmark = _inputs()
    config = _config(tmp_path)
    _write_verified_inputs(config, dataset)
    full_calendar = pd.DatetimeIndex(benchmark.date.drop_duplicates().sort_values())
    calls = Counter()
    for name in ('_load_verified_membership', '_load_bar_inputs', '_admit_bar_inputs'):
        original = getattr(market_inputs, name)

        def counted(*args, _name=name, _original=original, **kwargs):
            calls[_name] += 1
            if _name == '_admit_bar_inputs':
                assert kwargs['require_execution'] is True
            return _original(*args, **kwargs)

        monkeypatch.setattr(market_inputs, name, counted)
    first = _Run('first')
    loaded, version, universe = forward_workflow._load_formal_forward_dataset(
        config, dates, first, full_calendar=full_calendar)
    pd.testing.assert_frame_equal(loaded, dataset)
    assert calls == dict.fromkeys(calls, 1)
    second = _Run('second')
    repeated, repeated_version, repeated_universe = forward_workflow._load_formal_forward_dataset(
        config, dates, second, full_calendar=full_calendar)
    pd.testing.assert_frame_equal(repeated, loaded)
    assert (repeated_version, repeated_universe) == (version, universe)
    assert first.payload['market_admission'] == second.payload['market_admission']
    assert calls == dict.fromkeys(calls, 2)
