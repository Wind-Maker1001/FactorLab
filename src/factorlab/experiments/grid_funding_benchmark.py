"""Funding attribution on saved R06 executions, with immutable R05 grid references."""
from datetime import timedelta

from factorlab.experiments.grid_funding import read_csv, timestamp

CONTROLS = ('fixed_012', 'fixed_013', 'lag_B_geometric')
FIELDS = ('original_nav', 'funding', 'research_nav', 'original_profit', 'adjusted_profit',
          'break_even_observed_funding_multiplier', 'additional_adverse_funding_to_zero',
          'original_drawdown_pct', 'adjusted_hourly_drawdown_pct', 'tie_cashflow_difference')


def benchmark_trades(directory):
    trades = read_csv(directory / 'fills.csv')
    for row in trades:
        # R06 simulate executes on the completed bar close, not its OPEN label.
        row['event_time'] = (timestamp(row['execution_date']) + timedelta(hours=1)
                             - timedelta(microseconds=1)).isoformat()
    return trades








