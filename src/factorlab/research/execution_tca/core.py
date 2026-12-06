"""Signed implementation shortfall from immutable execution evidence."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal as D
from typing import Iterable

from factorlab.trading.contracts import (
    OrderEvent, OrderIntent, OrderStatus, Side, ZERO, decimal_value, utc,
)


@dataclass(frozen=True)
class Benchmark:
    """A historical price observation, not a reservation or limit price."""
    price: D
    at: datetime
    source: str

    def __post_init__(self):
        decimal_value(self.price, 'benchmark price', positive=True)
        utc(self.at)
        if not self.source:
            raise ValueError('benchmark source required')


@dataclass(frozen=True)
class Evaluation:
    """Counterfactual horizon fixed no later than the decision."""
    declared_at: datetime
    at: datetime
    benchmark: Benchmark

    def __post_init__(self):
        utc(self.declared_at)
        utc(self.at)
        if self.benchmark.at != self.at or self.declared_at > self.at:
            raise ValueError('evaluation requires its declared historical horizon')


@dataclass(frozen=True)
class Context:
    account: str
    strategy: str
    allocation: str | None
    currency: str
    evidence_class: str
    source: str
    multiplier: D = D(1)
    decision_at: datetime | None = None
    decision: Benchmark | None = None
    arrival: Benchmark | None = None
    submitted_at: datetime | None = None
    acknowledged_at: datetime | None = None
    first_fill_received_at: datetime | None = None
    evaluation: Evaluation | None = None
    liquidity: str | None = None
    fill_history_complete: bool = False

    def __post_init__(self):
        if not all((self.account, self.strategy, self.currency, self.source)):
            raise ValueError('identified account, strategy, currency and evidence source required')
        if self.evidence_class not in {'OFFICIAL_PAPER', 'HISTORICAL_REPLAY', 'SYNTHETIC', 'IMPACT_SCENARIO'}:
            raise ValueError('explicit evidence class required')
        decimal_value(self.multiplier, 'contract multiplier', positive=True)
        if type(self.fill_history_complete) is not bool:
            raise ValueError('fill history completeness must be boolean')
        for at in (self.decision_at, self.submitted_at, self.acknowledged_at, self.first_fill_received_at):
            if at is not None:
                utc(at)
        if self.decision is not None and (self.decision_at is None or self.decision.at > self.decision_at):
            raise ValueError('decision benchmark must have existed at the decision')
        if self.arrival is not None and self.decision_at is not None and self.arrival.at < self.decision_at:
            raise ValueError('arrival benchmark must follow the decision')
        if self.evaluation is not None and (self.decision_at is None or self.evaluation.declared_at > self.decision_at):
            raise ValueError('opportunity horizon must be declared by the decision')


@dataclass(frozen=True)
class Observation:
    event: OrderEvent
    liquidity_role: str | None = None

    def __post_init__(self):
        if self.liquidity_role not in {None, 'MAKER', 'TAKER'}:
            raise ValueError('liquidity role must be observed or UNKNOWN')


def _latency(start, end):
    if start is None or end is None:
        return None
    if end < start:
        raise ValueError('local timestamp regression')
    return D(str((end - start).total_seconds())) * 1000


def analyze_order(intent: OrderIntent, observations: Iterable[Observation], context: Context,
                  *, max_events: int = 10000) -> dict:
    """Aggregate cumulative confirmations once; never debit an account.

    Amounts are in context.currency, bps use decision-price filled notional.
    Local receive-to-receive latencies are distinct from exchange event time.
    The event budget bounds duplicate identity tracking for one order.
    """
    if max_events <= 0:
        raise ValueError('positive event budget required')
    quantity = fee = notional = ZERO
    roles = {'MAKER': ZERO, 'TAKER': ZERO, 'UNKNOWN': ZERO}
    role_counts = {'MAKER': 0, 'TAKER': 0, 'UNKNOWN': 0}
    seen = {}
    status = OrderStatus.UNKNOWN
    exchange_id = last_at = first_fill_at = None
    had_partial = False
    count = 0
    cumulative_notional = None
    fills = []
    for observation in observations:
        count += 1
        if count > max_events:
            raise ValueError('per-order event budget exceeded')
        event = observation.event
        if event.client_order_id != intent.client_order_id:
            raise ValueError('confirmation belongs to another order')
        previous = seen.get(event.event_id)
        if previous is not None:
            if previous != observation:
                raise ValueError('conflicting duplicate confirmation')
            continue
        seen[event.event_id] = observation
        if last_at is not None and event.event_time < last_at:
            raise ValueError('confirmation event time regression')
        if exchange_id is not None and event.exchange_order_id != exchange_id:
            raise ValueError('exchange order identity changed')
        delta = event.cumulative_filled_quantity - quantity
        fee_delta = event.cumulative_fee - fee
        if delta < 0 or fee_delta < 0 or event.cumulative_filled_quantity > intent.quantity:
            raise ValueError('cumulative regression or overfill')
        if (event.status == OrderStatus.FILLED) != (event.cumulative_filled_quantity == intent.quantity):
            raise ValueError('FILLED requires the requested quantity')
        if event.status in {OrderStatus.NEW, OrderStatus.SUBMITTED, OrderStatus.REJECTED} and event.cumulative_filled_quantity:
            raise ValueError('unfilled status contains a fill')
        if event.status == OrderStatus.PARTIALLY_FILLED and not ZERO < event.cumulative_filled_quantity < intent.quantity:
            raise ValueError('partial status requires partial quantity')
        if status in {OrderStatus.FILLED, OrderStatus.REJECTED} and event.status != status:
            raise ValueError('terminal confirmation changed')
        if delta == 0 and fee_delta != 0:
            raise ValueError('fee without incremental fill')
        if delta > 0:
            if event.fill_price is None:
                raise ValueError('incremental fill price missing')
            if context.arrival is not None and context.arrival.at > event.event_time:
                raise ValueError('arrival benchmark follows a fill')
            prefix_unresolved = not context.fill_history_complete and len(seen) == 1
            identified_quantity = None if prefix_unresolved else delta
            signed_quantity = (D(1) if intent.side == Side.BUY else D(-1)) * delta * context.multiplier
            fills.append(dict(event_id=event.event_id, source=event.source, event_at=event.event_time,
                              exchange_order_id=event.exchange_order_id,
                              observed_cumulative_quantity=event.cumulative_filled_quantity,
                              observed_cumulative_fee=event.cumulative_fee,
                              prefix_unresolved=prefix_unresolved, quantity=identified_quantity,
                              observed_incremental_price=event.fill_price,
                              fee=None if prefix_unresolved else fee_delta,
                              liquidity_role=observation.liquidity_role,
                              price_cost=None if prefix_unresolved or context.decision is None else
                                  signed_quantity * (event.fill_price - context.decision.price),
                              execution_price_cost=None if prefix_unresolved or context.arrival is None else
                                  signed_quantity * (event.fill_price - context.arrival.price)))
            notional += delta * event.fill_price * context.multiplier
            roles[observation.liquidity_role or 'UNKNOWN'] += fee_delta
            role_counts[observation.liquidity_role or 'UNKNOWN'] += 1
            if first_fill_at is None:
                first_fill_at = event.event_time
        if event.cumulative_filled_notional is not None:
            cumulative_notional = event.cumulative_filled_notional
        elif delta > 0 and cumulative_notional is not None:
            cumulative_notional += delta * event.fill_price
        if cumulative_notional is not None and context.fill_history_complete:
            # Contract cumulative notional is quantity × price, before multiplier.
            if cumulative_notional * context.multiplier != notional:
                raise ValueError('cumulative notional differs from incremental fills')
        quantity, fee = event.cumulative_filled_quantity, event.cumulative_fee
        status, last_at = event.status, event.event_time
        exchange_id = event.exchange_order_id
        had_partial |= ZERO < quantity < intent.quantity
    if not context.fill_history_complete:
        notional = cumulative_notional * context.multiplier if cumulative_notional is not None else (ZERO if quantity == 0 else None)
        if quantity:
            roles = {'MAKER': ZERO, 'TAKER': ZERO, 'UNKNOWN': fee}
            role_counts = {'MAKER': 0, 'TAKER': 0, 'UNKNOWN': 1}
    sign = D(1) if intent.side == Side.BUY else D(-1)
    remaining = intent.quantity - quantity
    decision = context.decision.price if context.decision else None
    arrival = context.arrival.price if context.arrival else None
    base = None if decision is None else quantity * decision * context.multiplier
    price_cost = None if decision is None or notional is None else sign * (notional - base)
    delay_cost = None if decision is None or arrival is None else sign * quantity * (arrival - decision) * context.multiplier
    execution_cost = None if arrival is None or notional is None else sign * (notional - quantity * arrival * context.multiplier)
    opportunity = None
    if context.evaluation is not None and decision is not None:
        if last_at is not None and last_at > context.evaluation.at:
            raise ValueError('evaluation precedes analyzed confirmations; use an as-of evidence cut')
        opportunity = sign * remaining * (context.evaluation.benchmark.price - decision) * context.multiplier
    # No observations is not evidence of zero fees or zero executions.
    known = bool(seen)
    return dict(
        account=context.account, strategy=context.strategy, allocation=context.allocation,
        currency=context.currency, multiplier=context.multiplier,
        evidence_class=context.evidence_class, source=context.source,
        client_order_id=intent.client_order_id, exchange_order_id=exchange_id,
        market=intent.market.value, instrument=intent.instrument_id, side=intent.side.value,
        order_type=intent.order_type.value, liquidity=context.liquidity,
        status=status.value, requested_quantity=intent.quantity,
        filled_quantity=quantity if known else None, unfilled_quantity=remaining if known else None,
        fill_rate=quantity / intent.quantity if known else None,
        had_partial=(True if had_partial else False if context.fill_history_complete else None) if known else None,
        filled_notional=notional if known else None,
        vwap=notional / quantity / context.multiplier if quantity and notional is not None else None,
        fill_history_complete=context.fill_history_complete,
        notional_identified=known and notional is not None,
        fee=fee if known else None,
        maker_fee=roles['MAKER'] if known and not role_counts['UNKNOWN'] else None,
        taker_fee=roles['TAKER'] if known and not role_counts['UNKNOWN'] else None,
        unknown_role_fee=roles['UNKNOWN'] if known else None,
        liquidity_role_fill_counts=role_counts if context.fill_history_complete else None,
        decision_price=decision, decision_price_source=context.decision.source if context.decision else None,
        decision_price_at=context.decision.at if context.decision else None,
        arrival_price=arrival, arrival_price_source=context.arrival.source if context.arrival else None,
        arrival_price_at=context.arrival.at if context.arrival else None,
        price_cost=price_cost if known else None, delay_price_cost=delay_cost if known else None,
        execution_price_cost=execution_cost if known else None,
        explicit_execution_cost=None if price_cost is None or not known else price_cost + fee,
        decision_filled_notional=base if known else None,
        price_cost_bps=price_cost / base * 10000 if base and price_cost is not None else None,
        opportunity_cost=opportunity if known else None, opportunity_is_counterfactual=True,
        evaluation_at=context.evaluation.at if context.evaluation else None,
        evaluation_declared_at=context.evaluation.declared_at if context.evaluation else None,
        evaluation_source=context.evaluation.benchmark.source if context.evaluation else None,
        decision_at=context.decision_at, submitted_local_at=context.submitted_at,
        acknowledged_local_at=context.acknowledged_at, first_fill_received_local_at=context.first_fill_received_at,
        decision_to_submission_local_ms=_latency(context.decision_at, context.submitted_at),
        submission_to_acknowledgment_local_ms=_latency(context.submitted_at, context.acknowledged_at),
        acknowledgment_to_first_fill_received_local_ms=_latency(context.acknowledged_at, context.first_fill_received_at),
        first_fill_event_at=first_fill_at if context.fill_history_complete else None,
        first_observed_fill_event_at=first_fill_at, last_confirmation_event_at=last_at,
        unique_confirmation_count=len(seen), fills=fills, nav_adjustment=ZERO,
    )
