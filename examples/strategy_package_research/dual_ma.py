"""Daily cash-market envelope over the existing DualMA crossover calculation.

A crossover changes the target at the next session open; no crossover retains
holdings, rather than continuously rebalancing to the previous target.
"""
from decimal import Decimal

import pandas as pd

from factorlab.strategies.dual_ma import crossover_indicators
from factorlab.strategies.protocol import DecisionV2, StrategySpecV2


class DailyDualMA:
    def __init__(self, account_id='research', symbol='SPY', max_weight='.8', calendar_id='replay-us'):
        self.account_id = account_id
        self.symbol = symbol
        self.max_weight = Decimal(max_weight)
        self.calendar_id = calendar_id

    def describe(self):
        return StrategySpecV2(
            strategy_id='daily-dual-ma', version='1', market='ALPACA_US_EQUITY',
            account_id=self.account_id, symbols=[self.symbol], decision_kind='target_weights',
            data=dict(data_types=['closed_bar'], history_limit=21, historical_observations=True,
                      account_fields=[], allocation_fields=[]),
            schedule=dict(kind='calendar', calendar_id=self.calendar_id,
                          timezone='America/New_York', event='close'),
            state=dict(version='1', migration='preserve', from_versions=[]),
            capital=dict(currency='USD', requested=Decimal(10000)),
            execution=dict(order_types=['MARKET'], time_in_force=['DAY'], shorting=False,
                           fractional_quantities=False, reduce_only=False))

    def decide(self, event, state):
        if event.get('historical', False):
            return DecisionV2('target_weights', state=dict(state))
        rows = event['symbols'][self.symbol]['history']['closed_bar']
        targets = {}
        if len(rows) >= 21:
            prices = pd.Series([float(row['payload']['close']) for row in rows])
            _, _, buy, sell = crossover_indicators(prices, 5, 20)
            if buy.iloc[-1]:
                targets[self.symbol] = self.max_weight
            elif sell.iloc[-1]:
                targets[self.symbol] = Decimal(0)
        return DecisionV2('target_weights', targets=targets, state=dict(state))
