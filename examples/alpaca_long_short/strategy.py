"""Minimal decision-only V2 example; account risk authorization is configured separately."""
from decimal import Decimal

from factorlab.strategies.protocol import DecisionV2, StrategySpecV2


class LongShortPortfolio:
    def __init__(self, account_id, targets, capital, economic_multipliers=None):
        self.account_id = account_id
        self.targets = {symbol: Decimal(weight) for symbol, weight in targets.items()}
        self.capital = Decimal(capital)
        self.multipliers = {symbol: Decimal(value) for symbol, value in (economic_multipliers or {}).items()}

    def describe(self):
        return StrategySpecV2(strategy_id='alpaca-long-short', version='1',
            market='ALPACA_US_EQUITY', account_id=self.account_id, symbols=list(self.targets),
            decision_kind='target_weights',
            data=dict(data_types=['closed_bar'], history_limit=1, historical_observations=False),
            schedule=dict(kind='interval', interval_seconds=60),
            state=dict(version='1', migration='preserve', from_versions=[]),
            capital=dict(currency='USD', requested=self.capital),
            execution=dict(order_types=['LIMIT'], time_in_force=['DAY'], shorting=True,
                fractional_quantities=False, reduce_only=False, economic_multipliers=self.multipliers))

    def decide(self, event, state):
        return DecisionV2('target_weights', targets=dict(self.targets),
                          state={'events': state.get('events', 0) + 1})


class PaperLifecycle(LongShortPortfolio):
    """One bounded short/cover/leveraged-long/flat sequence, driven by confirmed inventory."""

    def __init__(self, account_id, capital, symbol='F'):
        super().__init__(account_id, {symbol: '0'}, capital)
        self.symbol = symbol

    def describe(self):
        from dataclasses import replace
        return replace(super().describe(), strategy_id='alpaca-paper-lifecycle')

    def decide(self, event, state):
        phase = state.get('phase', 'SHORT')
        quantity = Decimal(str(event['allocation']['positions'].get(self.symbol, 0)))
        next_state = dict(state, events=state.get('events', 0) + 1)
        if phase == 'SHORT':
            weight = Decimal('-.7')
            if quantity < 0:
                phase, weight = 'COVER', Decimal(0)
        elif phase == 'COVER':
            weight = Decimal(0)
            if quantity == 0:
                phase, weight = 'LONG', Decimal('1.5')
        elif phase == 'LONG':
            weight = Decimal('1.5')
            if quantity > 0:
                next_state['leveraged_sleeve_cash'] = str(event['allocation']['cash'])
                official_cash = event['account'].get('cash')
                next_state['official_cash'] = None if official_cash is None else str(official_cash)
                phase, weight = 'FLAT', Decimal(0)
        else:
            weight = Decimal(0)
            if quantity == 0:
                phase = 'DONE'
        next_state['phase'] = phase
        return DecisionV2('target_weights', targets={self.symbol: weight}, state=next_state)

