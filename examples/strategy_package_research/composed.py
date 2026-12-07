"""Plain Python composition over V2; constructor settings are package configuration."""
from decimal import Decimal as D, localcontext
from fractions import Fraction

from factorlab.strategies.components import (
    factor_scores, prediction_scores, combine_scores, eligible_symbols, rank_scores,
    allocate_weights, risk_overlay, rebalance_due,
)
from factorlab.strategies.protocol import DecisionV2, StrategySpecV2


class ComposedMomentum:
    def __init__(self, symbols, *, lookback=20, second_window=60, direction=1,
                 count=5, threshold=None, trend_filter=True, allocation='equal',
                 gross='.8', per_name_cap='.4', risk_scale='1', rebalance_every=5,
                 band='.01', capital='10000', calendar_id='research-us',
                 prediction_source=None, market='ALPACA_US_EQUITY'):
        if any(type(value) is not int or not 1 <= value <= 999 for value in (lookback, second_window)):
            raise ValueError('signal windows must be integers in [1,999]')
        if direction not in {-1, 1} or type(count) is not int or count < 1:
            raise ValueError('positive count and direction +/-1 required')
        if allocation not in {'equal', 'score'}:
            raise ValueError('unknown allocation')
        if type(rebalance_every) is not int or rebalance_every < 1:
            raise ValueError('positive rebalance cadence required')
        self.symbols = list(symbols)
        self.prediction_references = {symbol: 'PREDICTION_' + symbol for symbol in self.symbols}
        self.lookback, self.second_window = lookback, second_window
        self.direction, self.count = direction, count
        self.threshold, self.trend_filter = threshold, trend_filter
        self.allocation = allocation
        self.gross, self.per_name_cap, self.risk_scale, self.band = map(D, (gross, per_name_cap, risk_scale, band))
        risk_overlay({}, gross_cap=self.gross, per_name_cap=self.per_name_cap, scale=self.risk_scale)
        if not self.band.is_finite() or self.band < 0:
            raise ValueError('nonnegative rebalance band required')
        self.rebalance_every, self.capital = rebalance_every, D(capital)
        self.calendar_id, self.prediction_source, self.market = calendar_id, prediction_source, market

    def describe(self):
        china = self.market == 'CHINA_ASHARE'
        data = dict(data_types=['closed_bar'],
                    history_limit=max(self.lookback + 1, self.second_window + 1, 20),
                    historical_observations=True, account_fields=['equity', 'positions'],
                    allocation_fields=['gross_cap'])
        if self.prediction_source is not None:
            data['references'] = {reference: {'prediction': {'source': self.prediction_source, 'history_limit': 1}}
                                  for reference in self.prediction_references.values()}
        return StrategySpecV2(
            strategy_id='composed-momentum', version='1', market=self.market,
            account_id='component-research', symbols=self.symbols, decision_kind='target_weights',
            data=data, schedule=dict(kind='calendar', calendar_id=self.calendar_id,
                timezone='Asia/Shanghai' if china else 'America/New_York', event='close'),
            state=dict(version='1', migration='preserve', from_versions=[]),
            capital=dict(currency='CNY' if china else 'USD', requested=self.capital),
            execution=dict(order_types=['MARKET'], time_in_force=['DAY'], shorting=False,
                           fractional_quantities=False, reduce_only=False))

    def decide(self, event, state):
        from factorlab.factors.momentum import MomentumFactor
        from factorlab.factors.registry import get_factor
        session = state.get('session', -1) + 1
        updated = dict(state, session=session)
        if event.get('historical', False):
            return DecisionV2('target_weights', state=updated)
        first = factor_scores(event, self.symbols, MomentumFactor(self.lookback))
        second = (prediction_scores(event, self.symbols, reference_symbols=self.prediction_references)
                  if self.prediction_source is not None else
                  factor_scores(event, self.symbols, MomentumFactor(self.second_window)))
        scores = combine_scores([first, second], [.5, .5])
        filters = []
        if self.trend_filter:
            trend = factor_scores(event, self.symbols, get_factor('PRICE_MA20'))
            filters.append({symbol: value > 0 for symbol, value in trend.items()})
        universe = eligible_symbols(self.symbols, *filters)
        selected = rank_scores(scores, universe, count=self.count, direction=self.direction,
                               threshold=self.threshold)
        desired = allocate_weights(self.symbols, selected, gross=self.gross,
                                   method=self.allocation, scores=scores)
        cap = min(self.gross, D(str(event['allocation']['gross_cap'])))
        with localcontext() as context:
            context.prec = max(28, len(cap.as_tuple().digits) + len(self.risk_scale.as_tuple().digits))
            effective_cap = cap * self.risk_scale
        desired = risk_overlay(desired, gross_cap=effective_cap,
                               per_name_cap=self.per_name_cap, scale=self.risk_scale)
        equity = D(str(event['account']['equity']))
        current = {symbol: D(str(event['account']['positions'][symbol]['quantity'])) *
                   D(str(event['symbols'][symbol]['history']['closed_bar'][-1]['payload']['close'])) / equity
                   for symbol in self.symbols}
        hard_risk = (sum(map(Fraction, current.values()), Fraction(0)) > Fraction(effective_cap) or
                     any(value > self.per_name_cap for value in current.values()))
        due = rebalance_due(session, state.get('last_rebalance'), every=self.rebalance_every,
                            current=current, desired=desired, band=self.band, hard_risk=hard_risk)
        if due:
            updated['last_rebalance'] = session
        return DecisionV2('target_weights', targets=desired if due else {}, state=updated)
