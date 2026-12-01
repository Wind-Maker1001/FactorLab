"""Incremental book/index equivalence and frozen matrix/empty-book semantics."""
import json
from pathlib import Path

import pytest

from factorlab.prediction.stress.monitor import LatencyHistogram, Monitor, synthetic_relations


MATRIX = json.loads((Path(__file__).resolve().parents[2] / 'configs/research/pm04_matrix.json').read_text())


def test_incremental_matches_full_after_level_deletion():
    relations = synthetic_relations(10, 2, MATRIX)
    incremental = Monitor(10, relations)
    full = Monitor(10, relations, incremental=False)
    for contract, price, quantity in [(0, 4500, 10), (1, 4400, 20), (0, 4500, 0), (1, 4400, 0)]:
        message = dict(contract=contract, side='ask', price=price, quantity=quantity)
        incremental.compute(incremental.update(message))
        full.compute(full.update(message))
        assert incremental.edges == full.edges
    assert incremental.recomputed < full.recomputed


def test_cost_refund_bounds_discount_and_premium():
    relation = synthetic_relations(2, 1, MATRIX)[0]
    assert relation.edge([.4, .5]) == pytest.approx(0)
    assert relation.edge([.6, .5]) == pytest.approx(-.1)


def test_empty_ask_is_unavailable_not_zero_cost():
    monitor = Monitor(2, synthetic_relations(2, 1, MATRIX))
    for price in (4600, 4700, 4800, 4900):
        monitor.compute(monitor.update(dict(contract=0, side='ask', price=price, quantity=0)))
    assert monitor.prices[0] is None
    assert monitor.edges == [None, None]


def test_histogram_bounds_and_empty():
    histogram = LatencyHistogram()
    assert histogram.report()['p99_ms'] is None
    for value in (1000, 2000, 3000):
        histogram.add(value)
    assert .002 <= histogram.report()['p50_ms'] <= .002022
    assert .003 <= histogram.report()['p99_ms'] <= .003033


def test_incomplete_matrix_rejected():
    with pytest.raises(ValueError, match='complete schema'):
        synthetic_relations(10, 1, dict(MATRIX, complete=False))
