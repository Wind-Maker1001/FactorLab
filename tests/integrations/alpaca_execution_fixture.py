"""Independent declaration for execution adapter tests."""
from decimal import Decimal

from factorlab.strategies.protocol import StrategySpecV2
from factorlab.trading.contracts import Market


def execution_spec(account_id='paper'):
    return StrategySpecV2(
        strategy_id='execution-fixture', version='1',
        market=Market.ALPACA_US_EQUITY.value, account_id=account_id,
        symbols=['SPY', 'IWM'], decision_kind='quantity_deltas',
        data=dict(data_types=['closed_bar', 'quote'], history_limit=2,
                  adjustment_basis='yahoo_ratio', historical_observations=False, feed='iex'),
        schedule=dict(kind='calendar', calendar_id='alpaca', timezone='America/New_York',
                      event='natural_week_open'),
        state=dict(version='execution-fixture-1', migration='preserve', from_versions=[]),
        capital=dict(currency='USD', requested=Decimal(0)),
        execution=dict(order_types=['LIMIT'], time_in_force=['DAY'], shorting=False,
                       fractional_quantities=True, reduce_only=False))
