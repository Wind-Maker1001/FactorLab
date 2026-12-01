"""V2 target weights on an exclusively bound, local simulated USD-M account."""
from decimal import Decimal as D

from factorlab.strategies.identity import content_identity
from factorlab.strategies.protocol import read_decision, validate_binding
from .contracts import FundingEvent, Market, OrderIntent, OrderType, Side, decimal_value
from .control import TradingController
from .paper import PaperBroker
from .portfolio_target import plan_targets
from .storage import dumps


class PaperStrategyExecution:
    """A local paper binding, not a capital allocator or exchange execution service.

    The caller owns capital_limit and injects quotes(receipt), returning Quote
    objects. Each admitted order is simulated in full at that injected price.
    A receipt and its fills commit in one PaperStore account transaction. Missing
    target symbols hold inventory; an explicit zero closes it. No terminal
    liquidation is inferred. One paper account belongs to exactly one binding.
    """

    def __init__(self, controller, *, binding, steps, capital_limit, quotes):
        if not isinstance(controller, TradingController) or not isinstance(controller.broker, PaperBroker):
            raise ValueError('local paper controller required')
        validate_binding(binding)
        decimal_value(capital_limit, 'capital_limit', positive=True)
        state = controller.broker.state
        if (state.market != Market.BINANCE_USDM or binding['market'] != state.market.value
                or binding['account_id'] != state.account_id
                or set(steps) != set(state.instruments)
                or any(i.quote_currency != 'USDT' for i in state.instruments.values())):
            raise ValueError('dedicated USDT USD-M paper account required')
        for step in steps.values():
            decimal_value(step, 'step', positive=True)
        self.controller, self.binding = controller, dict(binding)
        self.steps, self.capital_limit, self.quotes = dict(steps), capital_limit, quotes
        self.spec = None
        owner = dict(binding=self.binding, steps=self.steps, capital_limit=capital_limit,
                     simulation='injected_quote_full_fill')
        def bind():
            saved = controller.store.event_payload('paper-strategy-owner')
            if saved is None and (controller.broker.state.positions or controller.broker.state.orders):
                raise ValueError('cannot adopt existing paper inventory or orders')
            if saved is not None and saved != dumps(owner):
                raise ValueError('paper account already bound to another execution owner')
            controller.store.record_metadata('paper-strategy-owner', owner)
        controller._atomic(bind)

    def qualify(self, spec, binding, allocation):
        spec.require_binding(binding)
        if (binding != self.binding or spec.decision_kind not in {'target_weight', 'target_weights'}
                or set(spec.symbols) - set(self.steps)
                or spec.capital['currency'] != 'USDT'
                or spec.capital['requested'] > self.capital_limit
                or 'MARKET' not in spec.execution['order_types']
                or 'GTC' not in spec.execution['time_in_force']
                or not spec.execution['fractional_quantities'] and any(
                    step != step.to_integral_value() for step in self.steps.values())):
            raise ValueError('unsupported local paper execution requirements')
        # Allocation is an upstream projection, never permission to increase this
        # host-owned local paper cap.
        self.spec = spec

    def book_funding(self, event):
        """Book an already confirmed FundingEvent through the account owner."""
        if not isinstance(event, FundingEvent):
            raise ValueError('confirmed FundingEvent required')
        if event.symbol not in self.steps or event.event_time > self.controller.clock():
            raise ValueError('funding outside the local paper binding')
        return self.controller.replay(event)

    def execute(self, receipt):
        """Atomically persist simulated target execution, safe for receipt redelivery."""
        if self.spec is None or receipt['binding'] != self.binding:
            raise ValueError('qualified instance binding required')
        decision = read_decision(receipt['decision']).validate(self.spec)
        weights = decision.targets
        if sum((abs(w) for w in weights.values()), D(0)) > 1:
            raise ValueError('unlevered gross target exceeds one')
        c = self.controller
        key = 'paper-strategy:' + content_identity((self.binding, receipt['package_id'], receipt['event_id']))
        fingerprint = content_identity(receipt)
        def operation():
            saved = c.store.event_payload(key)
            if saved is not None:
                if saved != dumps(dict(receipt=fingerprint, simulation='injected_quote_full_fill')):
                    raise ValueError('paper execution receipt identity conflict')
                return
            injected = tuple(self.quotes(receipt))
            if len({q.instrument_id for q in injected}) != len(injected):
                raise ValueError('duplicate injected quote')
            if set(weights) - {q.instrument_id for q in injected}:
                raise ValueError('every explicit target requires an injected quote')
            for quote in injected:
                c.broker.set_quote(quote)
            account = c.account()
            equity = c.broker.state.cash['USDT'] + sum(
                (p.quantity * (p.mark_price-p.entry_price) for p in account.positions), D(0))
            # Freeze the receipt's sizing NAV across both phases. Realized fees
            # must not cause an unintended second rebalance of completed legs.
            # Reversal closes before opening; collateral admission remains live.
            for phase in range(2):
                account = c.account()
                legs = plan_targets(account=account, equity=max(D(0), min(equity, self.capital_limit)),
                    weights=weights, prices={q.instrument_id: q.price for q in injected},
                    steps=self.steps, owned_symbols=set(weights), fee_rate=c.broker.state.fee_rate,
                    margin=True)
                holdings = {p.instrument_id: p.quantity for p in account.positions}
                marks = {p.instrument_id: p.mark_price for p in account.positions}
                marks.update({q.instrument_id: q.price for q in injected})
                projected = dict(holdings)
                projected.update({leg.symbol: leg.target for leg in legs})
                opening = any(leg.target and (leg.target * holdings.get(leg.symbol, D(0)) <= 0
                    or abs(leg.target) > abs(holdings.get(leg.symbol, D(0)))) for leg in legs)
                if opening and sum((abs(quantity) * marks[symbol]
                        for symbol, quantity in projected.items()), D(0)) > self.capital_limit:
                    raise ValueError('projected portfolio exceeds paper capital limit')
                for n, leg in enumerate(legs):
                    current = next((p.quantity for p in c.account().positions
                                    if p.instrument_id == leg.symbol), D(0))
                    delta = -current if current * leg.target < 0 else leg.delta
                    if not delta:
                        continue
                    reducing = current * delta < 0 and abs(delta) <= abs(current)
                    intent = OrderIntent(market=c.broker.state.market, instrument_id=leg.symbol,
                        side=Side.BUY if delta > 0 else Side.SELL, order_type=OrderType.MARKET,
                        quantity=abs(delta), limit_price=None,
                        client_order_id=key[-40:] + f'-{phase}-{n}', reduce_only=reducing)
                    event = c._submit_in_transaction(intent)
                    if event is None:
                        raise ValueError('uncertain local paper submission')
                    filled = c.broker.fill(intent.client_order_id, abs(delta),
                                          c.broker.state.quotes[leg.symbol].price)
                    if filled is None or filled.cumulative_filled_quantity != abs(delta):
                        raise ValueError('local paper model requires full simulated fills')
            c.store.record_metadata(key, dict(receipt=fingerprint, simulation='injected_quote_full_fill'))
        return c._atomic(operation)
