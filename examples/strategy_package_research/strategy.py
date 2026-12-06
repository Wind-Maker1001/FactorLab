"""External, decision-only moving-average strategy with a causal regime reference."""
from decimal import Decimal

from factorlab.strategies.protocol import DecisionV2, StrategySpecV2


class MovingAverageReference:
    def __init__(self, market='ALPACA_US_EQUITY', symbols=None, capital='100000', lookback=3):
        if type(lookback) is not int or not 2 <= lookback <= 1000:
            raise ValueError('lookback must be an integer in [2, 1000]')
        self.market = market
        self.symbols = symbols if symbols is not None else ['IBM', 'ORCL']
        self.capital = Decimal(capital)
        self.lookback = lookback

    def describe(self):
        china = self.market == 'CHINA_ASHARE'
        return StrategySpecV2(
            strategy_id='external-moving-average-reference', version='1', market=self.market,
            account_id='synthetic-research', symbols=self.symbols, decision_kind='target_weights',
            data=dict(data_types=['closed_bar'], history_limit=self.lookback,
                      historical_observations=True, account_fields=[], allocation_fields=[],
                      references={'SYNTHETIC_REGIME': {'feature': {
                          'source': 'synthetic-regime-v1', 'history_limit': 1}}}),
            schedule=dict(kind='calendar', calendar_id='SYNTHETIC_SESSIONS_V1',
                          timezone='Asia/Shanghai' if china else 'America/New_York', event='close'),
            state=dict(version='1', migration='preserve', from_versions=[]),
            capital=dict(currency='CNY' if china else 'USD', requested=self.capital),
            execution=dict(order_types=['MARKET'], time_in_force=['DAY'], shorting=False,
                           fractional_quantities=False, reduce_only=False))

    def decide(self, event, state):
        if event.get('historical', False):
            return DecisionV2('target_weights', state=state)
        regime = event['references']['SYNTHETIC_REGIME']['history']['feature'][-1]['payload']['risk_on']
        targets = {}
        for symbol in self.symbols:
            history = event['symbols'][symbol]['history']['closed_bar']
            closes = [Decimal(str(bar['payload']['close'])) for bar in history]
            active = len(closes) >= self.lookback and closes[-1] > sum(closes) / len(closes)
            targets[symbol] = Decimal('.8') / len(self.symbols) if regime and active else Decimal(0)
        previous = state.get('targets', {})
        serialized = {symbol: str(weight) for symbol, weight in targets.items()}
        return DecisionV2('target_weights', targets=targets, state={
            'events': state.get('events', 0) + 1,
            'transitions': state.get('transitions', 0) + int(previous != serialized),
            'targets': serialized})
