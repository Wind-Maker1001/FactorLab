"""Actual generic replay artifacts feed existing risk and execution contracts."""
import json

import pandas as pd
import pytest

from factorlab.research.strategy_package_replay import run_replay
from factorlab.research.strategy_package_receipts import consume_replay, analyze_replays
from tests.research.test_strategy_package_replay import fixture


def test_two_actual_replays_risk_tca_and_net_equity(tmp_path):
    consumed = []
    for run_id in ('first', 'second'):
        root = tmp_path / run_id
        root.mkdir()
        release, definition, inputs = fixture(root)
        definition['output_level'] = 'standard'
        bars = json.loads(inputs['bars'].read_text())
        for row in bars:
            if row['date'] == '2026-11-19':
                row['raw_open'] = 13.
        inputs['bars'].write_text(json.dumps(bars))
        out = root / 'out'
        summary = run_replay(release, definition, inputs, out)
        receipt = consume_replay(out, inputs, run_id=run_id)
        consumed.append(receipt)
        nav = pd.read_parquet(out / 'nav.parquet')
        assert receipt.strategy.returns.iloc[0] == pytest.approx(nav.nav.iloc[0] - 1)
        assert (1 + receipt.strategy.returns).prod() == pytest.approx(summary['final_nav'])
        assert receipt.account.equity.iloc[-1] == pytest.approx(summary['final_nav'] * 10000)
        assert receipt.evidence['fee_residual'] == pytest.approx(0)
        assert receipt.evidence['tca_fee'] > 0
        assert receipt.strategy.actual_positions.groupby('timestamp').quantity.sum().iloc[-1] == 0
        assert len(receipt.tca) == summary['trades'] == 2
        for tca in receipt.tca:
            assert tca['decision_price'] is not None
            assert tca['linked_decision_receipt']
            assert tca['arrival_price'] is None
            assert tca['submission_to_acknowledgment_local_ms'] is None
            assert tca['impact'] == 'UNKNOWN'
            assert tca['original_requested_quantity'] is None
            assert tca['scope'] == 'RECONSTRUCTED_SINGLE_FILL_NOT_ORIGINAL_ORDER'
            assert tca['nav_adjustment'] == 0
        assert receipt.tca[-1]['decision_price'] == 12
        assert receipt.tca[-1]['vwap'] == 13
        assert receipt.tca[-1]['price_cost'] < 0
    labels = [r.strategy.identity.label for r in consumed]
    result = analyze_replays(consumed, weights=pd.Series([.5, .5], index=labels),
        at=pd.Timestamp('2026-11-21T00:00:00Z'),
        bootstrap_options=dict(repetitions=100, mean_block_length=2))
    assert result['aligned'].status == 'DATA_LIMITED'
    assert result['diagnostics']['status'] == 'DATA_LIMITED'
    assert len(result['net_mean_uncertainty']) == 2
    assert result['search'] is None
    with pytest.raises(ValueError, match='duplicate account|double counted|duplicate strategy'):
        analyze_replays([consumed[0], consumed[0]], weights=pd.Series([1.], index=[labels[0]]),
            at=pd.Timestamp('2026-11-21T00:00:00Z'))


def test_missing_decision_unknown_benchmark_and_input_binding(tmp_path):
    release, definition, inputs = fixture(tmp_path)
    out = tmp_path / 'out'
    run_replay(release, definition, inputs, out)
    (out / 'decisions.json').write_text('[]')
    receipt = consume_replay(out, inputs, run_id='missing')
    assert all(t['decision_price'] is None and t['price_cost'] is None for t in receipt.tca)
    inputs['bars'].write_text(inputs['bars'].read_text() + ' ')
    with pytest.raises(ValueError, match='immutable input'):
        consume_replay(out, inputs, run_id='changed')


def test_empty_fills_and_rejections_retained(tmp_path):
    release, definition, inputs = fixture(tmp_path)
    bars = json.loads(inputs['bars'].read_text())
    for row in bars:
        row['halted'] = True
    inputs['bars'].write_text(json.dumps(bars))
    out = tmp_path / 'out'
    summary = run_replay(release, definition, inputs, out)
    receipt = consume_replay(out, inputs, run_id='rejected')
    assert summary['trades'] == 0
    assert receipt.tca == ()
    assert len(receipt.rejections) == summary['rejections'] > 0
    assert receipt.strategy.returns.eq(0).all()
    assert receipt.strategy.actual_positions.quantity.eq(0).all()
    assert receipt.evidence['fee_residual'] == 0


def test_summary_output_rejected(tmp_path):
    release, definition, inputs = fixture(tmp_path)
    definition['output_level'] = 'summary'
    out = tmp_path / 'out'
    run_replay(release, definition, inputs, out)
    with pytest.raises(ValueError, match='standard/full'):
        consume_replay(out, inputs, run_id='summary')
