"""Independent shared-account execution receipt reconciliation."""
import numpy as np
import pandas as pd

from factorlab.errors import SchemaError


def audit_accounting(result, bars, initial_cash):
    """Reconcile shared-account receipts independently of valuation eligibility."""
    nav, trades, positions = result.nav, result.trades, result.positions
    flow = trades.assign(date=trades.execution_date,
        cash_flow=np.where(trades.side.eq('buy'), -trades.trade_notional, trades.trade_notional) - trades.transaction_cost)
    if not np.allclose(trades.cash_after, initial_cash + flow.cash_flow.cumsum(), rtol=1e-12, atol=1e-7):
        raise SchemaError('per-trade cash receipt does not reconcile')
    if not np.allclose(trades.trade_notional, trades.executed_shares * trades.execution_price, rtol=1e-12):
        raise SchemaError('executed notional does not reconcile')
    components = trades[['commission', 'stamp_duty', 'transfer_fee', 'side_fee', 'slippage']].sum(axis=1)
    if not np.allclose(components, trades.transaction_cost, rtol=1e-12, atol=1e-7):
        raise SchemaError('fee components do not reconcile')
    cash = initial_cash + flow.groupby('date').cash_flow.sum().reindex(nav.date, fill_value=0).cumsum().to_numpy()
    if not np.allclose(cash, nav.cash, rtol=1e-12, atol=1e-7):
        raise SchemaError('cash ledger does not reconcile to executed trades and fees')
    value = positions.groupby('date').market_value.sum().reindex(nav.date, fill_value=0).to_numpy()
    if not np.allclose(nav.cash + value, nav.portfolio_value, rtol=1e-12, atol=1e-7):
        raise SchemaError('equity ledger does not reconcile')
    if not np.allclose(nav.strategy_nav, nav.portfolio_value / initial_cash, rtol=1e-12):
        raise SchemaError('normalized equity does not reconcile')
    signed = trades.assign(date=trades.execution_date,
        shares=np.where(trades.side.eq('buy'), trades.executed_shares, -trades.executed_shares))
    symbols = sorted(set(bars.symbol))
    balances = signed.pivot_table(index='date', columns='symbol', values='shares', aggfunc='sum')
    balances = balances.reindex(index=pd.DatetimeIndex(nav.date), columns=symbols).fillna(0).cumsum()
    recorded = positions.pivot_table(index='date', columns='symbol', values='shares', aggfunc='sum')
    recorded = recorded.reindex(index=pd.DatetimeIndex(nav.date), columns=symbols).fillna(0)
    if not np.array_equal(balances.to_numpy(), recorded.to_numpy()):
        raise SchemaError('position ledger does not reconcile to executions')
    costs = trades.groupby('execution_date').transaction_cost.sum().reindex(nav.date, fill_value=0)
    if not np.allclose(costs, nav.transaction_cost, rtol=1e-12, atol=1e-7):
        raise SchemaError('daily costs do not reconcile')
    return dict(status='PASSED', cash=True, shares=True, equity=True, fees=True)



def audit_frozen_fees(result, config):
    """Recalculate each receipt through the same frozen fee schedule."""
    from datetime import date
    from factorlab.backtest.fees import FeeRule, FeeSchedule
    schedule = FeeSchedule([FeeRule(effective_from=date(1990, 1, 1), **config['fees'])])
    for trade in result.trades.itertuples(index=False):
        expected = schedule.calculate(trade.execution_date, trade.side, trade.trade_notional)
        for field in ('commission', 'stamp_duty', 'transfer_fee', 'side_fee', 'slippage'):
            if not np.isclose(getattr(trade, field), getattr(expected, field), rtol=1e-12, atol=1e-7):
                raise SchemaError(f'FROZEN_FEE_RECEIPT_MISMATCH: {trade.execution_date}/{trade.symbol}/{field}')
