"""Bounded taker-only prediction-market event replay, without network access."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_FLOOR
from heapq import heappush, heappop
from typing import TYPE_CHECKING

from factorlab.trading.contracts import decimal_value, utc
from ..research.fees import order_charges, order_fee, rule_at
from ..research.economics import outcome_matches

if TYPE_CHECKING:
    from ..schema import OrderBookSnapshot

D = Decimal


@dataclass(frozen=True)
class LegOrder:
    leg_id: str
    platform: str
    contract_id: str
    outcome: str
    token_id: str | None
    quantity: Decimal
    step: Decimal
    limit_price: Decimal
    currency: str
    price_tick: Decimal

    def __post_init__(self):
        decimal_value(self.quantity, 'order quantity', positive=True)
        decimal_value(self.step, 'quantity step', positive=True)
        decimal_value(self.limit_price, 'limit price', positive=True)
        decimal_value(self.price_tick, 'price tick', positive=True)
        if self.limit_price > 1:
            raise ValueError('limit price exceeds payout')


@dataclass(frozen=True)
class Decision:
    episode_id: str
    observed_at: datetime
    legs: tuple[LegOrder, ...]


@dataclass(frozen=True)
class SettlementEvent:
    platform: str
    leg_id: str
    observed_at: datetime
    event_id: str
    kind: str
    payout: Decimal = D(0)
    refund_fraction: Decimal = D(0)


class Replay:
    """Full snapshots only; PM-01 Book handles transport deltas before admission.

    Level quantities are consumed across all orders until the next actual full
    snapshot. Overlapping episodes for an asset are excluded. IOC legs execute
    independently at one configured latency, and residual exposure is retained.
    Snapshot renewal assumes displayed liquidity remains available to a taker;
    results are virtual, not historical queue-position execution evidence.
    """
    def __init__(self, accounts, fee_rules, *, latency, max_age, max_skew,
                 resolution, evidence_level='B'):
        if latency < timedelta(0) or max_age < timedelta(0) or max_skew < timedelta(0):
            raise ValueError('negative time policy')
        if resolution <= timedelta(0) or evidence_level not in {'B', 'C'}:
            raise ValueError('real book evidence and positive resolution required')
        if latency and latency < resolution:
            raise ValueError('latency below observed sampling resolution is unidentifiable')
        self.accounts, self.fee_rules = accounts, fee_rules
        self.latency, self.max_age, self.max_skew = latency, max_age, max_skew
        self.resolution, self.evidence_level = resolution, evidence_level
        self.books, self.seen, self.results, self.queue = {}, set(), [], []
        self.sequence = 0
        self.claimed = set()

    def _snapshot(self, snapshot: 'OrderBookSnapshot'):
        source = snapshot.source
        at = datetime.fromisoformat(source.received_at.replace('Z', '+00:00'))
        utc(at)
        identity = source.platform, source.raw_sha256, snapshot.contract_id, snapshot.token_id
        if identity in self.seen:
            return
        self.seen.add(identity)
        if not source.raw_sha256 or not source.endpoint:
            raise ValueError('real book provenance required')
        if self.evidence_level == 'C' and (snapshot.observation != 'websocket' or snapshot.sequence is None):
            raise ValueError('C replay requires a sequenced event stream')
        book_key = source.platform, snapshot.contract_id, snapshot.token_id
        previous = self.books.get(book_key)
        if previous and self.evidence_level == 'C' and snapshot.sequence != previous['sequence'] + 1:
            raise ValueError('sequence gap: C evidence must be split at transport gaps')
        levels = []
        for level in snapshot.levels:
            decimal_value(level.price, 'book price')
            decimal_value(level.quantity, 'book quantity')
            if level.price > 1:
                raise ValueError('book price exceeds payout fraction')
            # A derived complementary quote may share liquidity with its source.
            # Do not double-count it as independent executable inventory.
            if level.side == 'ask' and not level.derived and level.price > 0:
                levels.append([level.outcome, level.token_id, level.price, level.quantity])
        self.books[book_key] = dict(time=at, levels=sorted(levels, key=lambda r: r[2]),
                                   currency=snapshot.currency, sequence=snapshot.sequence)

    def _execute(self, decision, at):
        legs = decision.legs
        if len({leg.leg_id for leg in legs}) != len(legs):
            raise ValueError('duplicate leg identity')
        times = []
        books = []
        for leg in legs:
            book = self.books.get((leg.platform, leg.contract_id, leg.token_id))
            books.append(book)
            if book:
                times.append(book['time'])
        synchronized = len(times) == len(legs) and max(times) - min(times) <= self.max_skew
        rows = []
        for leg, book in zip(legs, books):
            row = dict(leg_id=leg.leg_id, requested=leg.quantity, filled=D(0),
                       fee=D(0), notional=D(0), status='unavailable')
            rows.append(row)
            if not synchronized or book is None or at - book['time'] > self.max_age:
                continue
            if book['time'] > at or book['currency'] != leg.currency:
                raise ValueError('future book or currency mismatch')
            account = self.accounts[leg.platform]
            if account.currency != leg.currency:
                raise ValueError('account/leg currency mismatch')
            if leg.leg_id in account.closed:
                row['status'] = 'settled'
                continue
            if leg.leg_id in self.claimed:
                row['status'] = 'overlapping_exposure'
                continue
            fee_rule = rule_at(self.fee_rules, leg.platform, at)
            fills, selected = [], []
            remaining = (leg.quantity / leg.step).to_integral_value(rounding=ROUND_FLOOR) * leg.step
            limit = (leg.limit_price / leg.price_tick).to_integral_value(rounding=ROUND_FLOOR) * leg.price_tick
            for level in book['levels']:
                outcome, token, price, available = level
                if not outcome_matches(leg.outcome, leg.token_id, outcome, token) or price > limit:
                    continue
                if price % leg.price_tick:
                    raise ValueError('book price violates point-in-time tick rule')
                quantity = (min(remaining, available) / leg.step).to_integral_value(rounding=ROUND_FLOOR) * leg.step
                # Monotone cost allows bounded integer search for affordable size.
                low, high = 0, int(quantity / leg.step)
                while low < high:
                    mid = (low + high + 1) // 2
                    candidate = fills + [(leg.step * mid, price)]
                    cost = sum((q * p for q, p in candidate), D(0)) + order_fee(fee_rule, candidate)
                    if cost <= account.cash:
                        low = mid
                    else:
                        high = mid - 1
                quantity = low * leg.step
                if quantity:
                    fills.append((quantity, price))
                    selected.append((level, quantity))
                    remaining -= quantity
                if not remaining:
                    break
            if not fills:
                row['status'] = 'insufficient_cash_or_depth'
                continue
            fee = order_fee(fee_rule, fills)
            charges = order_charges(fee_rule, fills)
            for i, ((quantity, price), (level, _)) in enumerate(zip(fills, selected)):
                allocated_fee = charges[i]
                account.buy(leg.leg_id, quantity, price, allocated_fee, at,
                            event_id=f'{decision.episode_id}:{leg.leg_id}:{i}')
                level[3] -= quantity
            self.claimed.add(leg.leg_id)
            row.update(filled=sum((q for q, _ in fills), D(0)), fee=fee,
                       notional=sum((q * p for q, p in fills), D(0)))
            row['status'] = 'complete' if row['filled'] == leg.quantity else 'partial'
        self.results.append(dict(episode_id=decision.episode_id, observed_at=decision.observed_at,
                                 executed_at=at, evidence_level=self.evidence_level,
                                 complete=all(r['status'] == 'complete' for r in rows), legs=rows))

    def run(self, snapshots, decisions, settlements=()):
        """Merge inputs by receive time. Books precede decisions at equal instants.

        Decisions must originate in information available at observed_at; this
        runner never discovers signals from subsequent prices or settlement.
        """
        for snapshot in snapshots:
            at = datetime.fromisoformat(snapshot.source.received_at.replace('Z', '+00:00'))
            utc(at)
            self.sequence += 1
            heappush(self.queue, (at, 0, self.sequence, snapshot))
        ids = set()
        for decision in decisions:
            utc(decision.observed_at)
            if decision.episode_id in ids or not decision.legs:
                raise ValueError('unique nonempty episode decisions required')
            ids.add(decision.episode_id)
            self.sequence += 1
            heappush(self.queue, (decision.observed_at + self.latency, 1, self.sequence, decision))
        settlement_ids = set()
        for settlement in settlements:
            utc(settlement.observed_at)
            if settlement.kind not in {'resolution', 'payment'} or settlement.event_id in settlement_ids:
                raise ValueError('unique settlement identity and supported lifecycle event required')
            settlement_ids.add(settlement.event_id)
            self.sequence += 1
            priority = -2 if settlement.kind == 'resolution' else -1
            heappush(self.queue, (settlement.observed_at, priority, self.sequence, settlement))
        while self.queue:
            at, kind, _, item = heappop(self.queue)
            if kind == -2:
                account = self.accounts[item.platform]
                # Unowned resolutions are market facts, not strategy assets.
                if item.leg_id in account.inventory:
                    account.resolve(item.leg_id, at, payout=item.payout,
                                    refund_fraction=item.refund_fraction, event_id=item.event_id)
                else:
                    account.closed.add(item.leg_id)
            elif kind == -1:
                account = self.accounts[item.platform]
                if item.leg_id in account.receivables:
                    account.pay(item.leg_id, at, event_id=item.event_id)
            elif kind == 0:
                self._snapshot(item)
            else:
                self._execute(item, at)
        return self.results
