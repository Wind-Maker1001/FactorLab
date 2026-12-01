"""Demo-only, one-shot MARKET roundtrip followed by LIMIT cancel acceptance."""
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR

from factorlab.strategies.protocol import StrategySpecV2, DecisionV2
from factorlab.trading import Market, OrderIntent, OrderType, Side


class Acceptance:
    def __init__(self, account_id, strategy_id, symbol, quantity, max_notional, min_notional,
                 step_size, tick_size):
        self.account_id, self.strategy_id, self.symbol = account_id, strategy_id, symbol
        self.quantity, self.max_notional = D(quantity), D(max_notional)
        self.minimum, self.step, self.tick = D(min_notional), D(step_size), D(tick_size)

    def describe(self):
        return StrategySpecV2(strategy_id=self.strategy_id, version='1', market='BINANCE_USDM',
            account_id=self.account_id, symbols=[self.symbol], decision_kind='orders',
            data=dict(data_types=['closed_bar', 'order_event'], history_limit=1,
                      historical_observations=False),
            schedule=dict(kind='interval', interval_seconds=60),
            state=dict(version='1', migration='preserve', from_versions=[]),
            capital=dict(currency='USDT', requested=D(10)),
            execution=dict(order_types=['MARKET', 'LIMIT'], time_in_force=['GTC'],
                           shorting=True, fractional_quantities=True, reduce_only=True))

    def order(self, native, side, quantity, *, price=None, reduce=False):
        return OrderIntent(Market.BINANCE_USDM, self.symbol, side,
            OrderType.MARKET if price is None else OrderType.LIMIT, quantity,
            limit_price=price, client_order_id=native, time_in_force='GTC', reduce_only=reduce)

    def decide(self, event, state):
        state = dict(state)
        phase = state.get('phase', 'START')
        if phase == 'DONE' or event.get('historical'):
            return DecisionV2('orders', state=state)
        context = event['symbols'][self.symbol]
        observation = context['observations'].get('order_event')
        report = None if observation is None else observation['payload']
        if report is not None:
            mapping = event['context']['execution']['native_to_client']
            expected = state.get('native')
            if expected is None or report['client_order_id'] != mapping.get(expected):
                return DecisionV2('orders', state=state)
            status = str(getattr(report['status'], 'value', report['status']))
            filled = D(str(report['cumulative_filled_quantity']))
            if phase == 'OPEN' and status == 'FILLED':
                state.update(phase='CLOSE', native='p16-market-close')
                return DecisionV2('orders', orders=(self.order(state['native'], Side.SELL, filled, reduce=True),), state=state)
            if phase == 'CLOSE' and status == 'FILLED':
                state.update(phase='PLACE_LIMIT', native=None)
            elif phase in {'OPEN', 'CLOSE'} and status in {'REJECTED', 'CANCELED', 'EXPIRED'}:
                # A failed acceptance turn must be handled by the operator, not silently retried.
                state.update(phase='STOPPED', failure=status)
            elif phase == 'LIMIT' and status in {'SUBMITTED', 'PARTIALLY_FILLED'}:
                state.update(phase='CANCEL', filled=str(filled))
                return DecisionV2('orders', cancellations=({'symbol': self.symbol,
                    'client_order_id': report['client_order_id']},), state=state)
            elif phase in {'LIMIT', 'CANCEL'} and status in {'FILLED', 'CANCELED', 'EXPIRED'}:
                if filled:
                    state.update(phase='LIMIT_FLATTEN', native='p16-limit-fill-close')
                    return DecisionV2('orders', orders=(self.order(state['native'], Side.SELL, filled, reduce=True),), state=state)
                state.update(phase='DONE', cancellation_status=status)
            elif phase == 'LIMIT_FLATTEN' and status == 'FILLED':
                state.update(phase='DONE', cancellation_status='FILLED_BEFORE_CANCEL')
            return DecisionV2('orders', state=state)
        if phase not in {'START', 'PLACE_LIMIT'} or event['data_type'] != 'closed_bar':
            return DecisionV2('orders', state=state)
        price = D(str(context['observations']['closed_bar']['payload']['close']))
        if self.quantity % self.step or self.quantity*price < self.minimum or self.quantity*price > self.max_notional:
            raise ValueError('acceptance order outside fixed quantity/notional boundary')
        if phase == 'START':
            inventory = event['context']['grid_accounts'][self.symbol]['inventory']
            if inventory:
                raise ValueError('acceptance requires a flat validation sleeve')
            state.update(phase='OPEN', native='p16-market-open')
            return DecisionV2('orders', orders=(self.order(state['native'], Side.BUY, self.quantity),), state=state)
        limit = (price*D('.98')/self.tick).to_integral_value(rounding=ROUND_FLOOR)*self.tick
        quantity = max(self.quantity, (self.minimum/limit/self.step).to_integral_value(rounding=ROUND_CEILING)*self.step)
        if quantity*price > self.max_notional:
            raise ValueError('resting acceptance order exceeds fixed notional boundary')
        state.update(phase='LIMIT', native='p16-limit-cancel')
        return DecisionV2('orders', orders=(self.order(state['native'], Side.BUY, quantity, price=limit),), state=state)
