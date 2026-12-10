"""Synthetic execution, causal signals and strict no-fill valuation boundaries."""
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from factorlab.backtest.execution import AShareExecutionBacktester, ExecutionBacktestConfig, PositionBook
from factorlab.backtest.fees import FeeSchedule
from factorlab.errors import ConfigurationError, SchemaError
from factorlab.strategies.real_shared_portfolio import InputBlocked, audit_ledger, evaluate, execute, monthly_targets

SYMBOLS = ['000001.SZ', '601857.SH']


def fixture():
    config = dict(
        initial_cash=10010,
        momentum_lookback=20, momentum_max_holdings=5, momentum_weight_cap=.2,
        execution_reference_symbol=SYMBOLS[1],
        bars_sha256='SYNTHETIC_CONSTANT_PRICE_PANEL',
        return_basis='RAW_PRICE_RETURN_NET_OF_TRADING_COSTS',
        fees=dict(commission_bps=3, minimum_commission_cny=5, slippage_bps=5,
                  stamp_duty_bps=10, transfer_fee_bps=0),
    )
    dates = pd.bdate_range('2016-01-04', periods=25)
    history_dates = pd.bdate_range(end=dates[-1], periods=55)
    history = pd.DataFrame([dict(date=d, symbol=s, raw_open=10., raw_high=10., raw_low=10., raw_close=10.,
        volume=100000., trade_status=1, is_st=0) for d in history_dates for s in SYMBOLS])
    reference = history.loc[history.symbol.eq('601857.SH') & history.date.isin(dates)].copy()
    return config, dates, history, reference


def test_shared_cash_order_lots_fees_and_daily_valuation():
    config, dates, history, reference = fixture()
    result, targets, _, audit = execute(history, dates, SYMBOLS, reference, 'equal_weight', config)
    first = result.trades.loc[result.trades.execution_date.eq(dates[1])]
    assert first.symbol.tolist() == SYMBOLS
    assert first.executed_shares.tolist() == [500, 400]
    assert 'cash_constraint' in set(result.rejections.reason)
    assert (result.trades.executed_shares % 100 == 0).all()
    assert result.nav.iloc[0].cash == pytest.approx(config['initial_cash'] - first.trade_notional.sum() - first.transaction_cost.sum())
    assert audit['status'] == 'PASSED'
    assert targets.groupby('date').target_weight.sum().eq(1).all()
    assert (result.trades.execution_date > result.trades.signal_date).all()
    nav, evaluation, metrics = evaluate(result, dates, dict(config, universe_id='SYNTHETIC_SHARED_UNIVERSE'), 'equal_weight', source_kind='SYNTHETIC')
    assert len(nav) == len(dates)
    assert nav.iloc[0].cash == config['initial_cash']
    assert metrics['market_index_status'] == 'UNAVAILABLE'
    assert metrics['total_return'] is None
    assert metrics['total_return_status'] == 'TOTAL_RETURN_UNAVAILABLE'
    assert evaluation.context.benchmark_id == 'MODEL_CASH_ZERO_RETURN_NOT_INDEX'
    assert metrics['fees']['transaction_cost'] == pytest.approx(result.trades.transaction_cost.sum())


@pytest.mark.parametrize('corruption', ['missing_day', 'missing_close', 'missing_open', 'duplicate', 'invalid_ohlc'])
def test_missing_prices_cannot_become_stale_marks(corruption):
    config, dates, history, reference = fixture()
    key = history.date.eq(dates[5]) & history.symbol.eq(SYMBOLS[0])
    if corruption == 'missing_day':
        history = history.loc[~key]
    elif corruption == 'duplicate':
        history = pd.concat([history, history.loc[key]])
    else:
        history.loc[key, {'missing_close': 'raw_close', 'missing_open': 'raw_open', 'invalid_ohlc': 'raw_high'}[corruption]] = 9. if corruption == 'invalid_ohlc' else np.nan
    with pytest.raises(InputBlocked):
        execute(history, dates, SYMBOLS, reference, 'equal_weight', config)


def test_missing_execution_reference_blocks_without_synthetic_index():
    config, dates, history, reference = fixture()
    with pytest.raises(InputBlocked):
        execute(history, dates, SYMBOLS, reference.iloc[1:], 'equal_weight', config)


@pytest.mark.parametrize('field', ['cash', 'portfolio_value'])
def test_ledger_audit_detects_cash_or_equity_corruption(field):
    config, dates, history, reference = fixture()
    result, _, _, _ = execute(history, dates, SYMBOLS, reference, 'equal_weight', config)
    nav = result.nav.copy()
    nav.loc[0, field] += 1
    with pytest.raises(SchemaError):
        audit_ledger(replace(result, nav=nav), history, config['initial_cash'])


def test_ledger_audit_detects_share_corruption():
    config, dates, history, reference = fixture()
    result, _, _, _ = execute(history, dates, SYMBOLS, reference, 'equal_weight', config)
    positions = result.positions.copy()
    positions.loc[0, 'shares'] += 100
    with pytest.raises(SchemaError):
        audit_ledger(replace(result, positions=positions), history, config['initial_cash'])


def test_momentum_is_causal_and_unallocated_capital_stays_cash():
    _, dates, history, _ = fixture()
    a, _ = monthly_targets(history, dates, SYMBOLS, 'momentum')
    changed = history.copy()
    changed.loc[changed.date > dates[0], 'raw_close'] *= 100
    b, _ = monthly_targets(changed, dates, SYMBOLS, 'momentum')
    pd.testing.assert_frame_equal(a.loc[a.date.eq(dates[0])], b.loc[b.date.eq(dates[0])])
    first = a.loc[a.date.eq(dates[0])]
    assert first.target_weight.tolist() == [.2, .2]
    config, dates, history, reference = fixture()
    result, _, _, _ = execute(history, dates, SYMBOLS, reference, 'momentum', config)
    first_cost = result.trades.loc[result.trades.execution_date.eq(dates[1]), 'transaction_cost'].sum()
    assert result.nav.iloc[0].cash >= .6 * config['initial_cash'] - first_cost


def test_momentum_top_five_rank_and_lexical_ties():
    _, dates, history, _ = fixture()
    source = history.loc[history.symbol.eq(SYMBOLS[0])]
    symbols = [f'{i:06d}.SZ' for i in range(1, 8)]
    panel = pd.concat([source.assign(symbol=s) for s in reversed(symbols)])
    targets, _ = monthly_targets(panel, dates, symbols, 'momentum')
    first = targets.loc[targets.date.eq(dates[0])]
    assert first.loc[first.target_weight.gt(0), 'symbol'].tolist() == symbols[:5]
    assert first.target_weight.sum() == pytest.approx(1.)


def test_insufficient_warmup_emits_real_zero_snapshot():
    config, dates, history, reference = fixture()
    history = history.loc[history.date.isin(dates)]
    result, targets, decisions, audit = execute(history, dates, SYMBOLS, reference, 'momentum', config)
    assert decisions.iloc[0].reason == 'INSUFFICIENT_HISTORY_CASH'
    assert targets.loc[targets.date.eq(dates[0]), 'target_weight'].eq(0).all()
    assert result.nav.iloc[0].cash == config['initial_cash']
    assert audit['status'] == 'PASSED'


def test_terminal_signal_is_recorded_but_not_submitted():
    _, _, history, _ = fixture()
    dates = pd.DatetimeIndex(['2016-01-29', '2016-02-01'])
    targets, decisions = monthly_targets(history, dates, SYMBOLS, 'momentum')
    assert not targets.date.eq(dates[-1]).any()
    assert decisions.iloc[-1].reason == 'NO_NEXT_OBSERVED_OPEN'


def test_next_open_sizes_orders_not_signal_close():
    config, dates, history, reference = fixture()
    mask = history.date.ge(dates[1]) & history.symbol.eq(SYMBOLS[0])
    history.loc[mask, ['raw_open', 'raw_close', 'raw_high', 'raw_low']] = 10.5
    result, _, _, _ = execute(history, dates, SYMBOLS, reference, 'equal_weight', config)
    first = result.trades.iloc[0]
    assert first.execution_date == dates[1]
    assert first.execution_price == 10.5
    assert first.executed_shares == 400


@pytest.mark.parametrize('mode,reason', [('suspended', 'suspended'), ('limit', 'buy_price_limit'), ('st_limit', 'buy_price_limit')])
def test_suspension_and_price_limit_rejections_have_no_retry(mode, reason):
    config, dates, history, reference = fixture()
    mask = history.date.eq(dates[1]) & history.symbol.eq(SYMBOLS[0])
    if mode == 'suspended':
        history.loc[mask, ['trade_status', 'volume']] = [0, 0]
    else:
        history.loc[mask, ['raw_open', 'raw_high', 'raw_low', 'raw_close']] = 10.5 if mode == 'st_limit' else 11.
        if mode == 'st_limit':
            history.loc[history.symbol.eq(SYMBOLS[0]), 'is_st'] = 1
    result, _, _, _ = execute(history, dates, SYMBOLS, reference, 'equal_weight', config)
    assert reason in set(result.rejections.reason)
    assert result.trades.loc[result.trades.symbol.eq(SYMBOLS[0]) & result.trades.execution_date.lt(pd.Timestamp('2016-02-01'))].empty


def test_t_plus_one_book_prevents_same_day_sale():
    book = PositionBook()
    day = pd.Timestamp('2016-01-04')
    book.buy(SYMBOLS[0], day, 100)
    assert book.sellable_shares(SYMBOLS[0], day) == 0
    assert book.sellable_shares(SYMBOLS[0], day + pd.Timedelta(days=1)) == 100
    with pytest.raises(ConfigurationError, match='non-sellable'):
        book.sell(SYMBOLS[0], day, 100)


def test_weight_sum_is_rejected_by_existing_engine():
    config, dates, history, reference = fixture()
    engine = AShareExecutionBacktester(ExecutionBacktestConfig(benchmark_open_price_column='raw_open', benchmark_close_price_column='raw_close'), FeeSchedule.a_share_default())
    targets = pd.DataFrame(dict(date=[dates[0]] * 2, symbol=SYMBOLS, target_weight=[.6, .6]))
    with pytest.raises(SchemaError, match='sum'):
        engine.run_target_weights(targets, history, reference)


@pytest.mark.parametrize('artifact', ['nav', 'trades', 'rejections', 'decisions', 'target_comparison'])
def test_saved_execution_artifact_drift_is_rejected(tmp_path, artifact):
    from factorlab.dataset.identity import file_hash
    from factorlab.dataset.identity import verify_binding

    config, dates, history, reference = fixture()
    result, _, decisions, _ = execute(history, dates, SYMBOLS, reference, 'equal_weight', config)
    nav, _, metrics = evaluate(result, dates, dict(config, universe_id='SYNTHETIC_SHARED_UNIVERSE'), 'equal_weight', source_kind='SYNTHETIC')
    frames = dict(nav=nav, trades=result.trades, rejections=result.rejections,
                  decisions=decisions, target_comparison=result.target_comparison)
    for name, frame in frames.items():
        frame.to_csv(tmp_path / (name + '.csv'), index=False)
    binding = {str(tmp_path / (name + '.csv')): file_hash(tmp_path / (name + '.csv')) for name in frames}
    verify_binding(binding)
    assert metrics['total_return'] is None
    assert metrics['total_return_status'] == 'TOTAL_RETURN_UNAVAILABLE'
    (tmp_path / (artifact + '.csv')).write_text('altered private receipt')
    with pytest.raises(ValueError, match='frozen input changed'):
        verify_binding(binding)
