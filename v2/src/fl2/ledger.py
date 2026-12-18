"""Shared account projection; signed integer lots and quote-currency cash."""
from decimal import Decimal as D, ROUND_CEILING

from .alpaca import Alpaca
from .decisions import _integer, unsupported
from .quotes import number, price as valid_price, settlement
from .amounts import CENT, RATE, ledger_context, money, split, split_amount
from .usdm import Futures, WholeContracts


def _deltas(held, targets, orders):
    remaining = {k: max(0, qty) - held.get(k, 0) for k, qty in targets.items()}
    for order in orders:
        sign = 1 if order['qty'] > 0 else -1
        for owner, qty in order['owners'].items():
            if owner in remaining:
                remaining[owner] -= sign * qty
    return remaining


def terminal_evidence(event):
    return {k: event[k] for k in ('reason', 'ended_at', 'received_at') if k in event}


class Pool:
    control = 'RUNNING'
    control_time = -1

    simulation_id = None

    def __init__(self, asset, cash):
        self.asset = asset
        self.cash = D(cash)
        self.fees = self.funding = self.realized = D(0)
        self.positions = {}
        self.state = {}
        self.flows = {}
        self.marks = {}
        self.cost = {}
        self.actions = {}
        self.legacy_dividends = {}
        self.pending = {}
        self.unsettled = []
        self.remote_cursor = self.count = 0
        self.time = self.decision_time = -1

    @property
    def market(self):
        return {'stock': Alpaca, 'perp': Futures}[self.asset]

    def position(self, symbol):
        return sum(self.positions.get(symbol, {}).values())

    @property
    def pool(self):
        return self

    @property
    @ledger_context()
    def reserved(self):
        return sum((self.reservation(o) for o in self.pending.values()), D(0))

    @ledger_context()
    def reservation(self, order):
        return abs(order['qty']) * D(order['reserve'])

    @property
    @ledger_context()
    def available(self):
        return self.market.balances(self)[2] - self.reserved

    @property
    @ledger_context()
    def receivable(self):
        return sum((D(v) for a in self.actions.values() for v in a.get('due', {}).values()), D(0))

    @ledger_context()
    def snapshot(self):
        nav, margin, usable = self.market.balances(self)
        reserved = self.reserved
        return dict(**(dict(receivable=str(self.receivable)) if self.actions else {}), cash=str(self.cash), nav=str(nav), margin=str(margin), reserved=str(reserved),
                    available=str(usable - reserved), fees=str(self.fees), funding=str(self.funding),
                    realized=str(self.realized), orders=self.count,
                    positions={k: v.copy() for k, v in self.positions.items()})

    @ledger_context()
    def post(self, event):
        self._post(event)

    def _post(self, event):
        symbol, qty = event['symbol'], event['qty']
        oid = event['oid']
        order = self.pending.get(oid)
        if not _integer(qty) or not qty:
            raise ValueError('invalid fill quantity')
        if oid is None:
            if self.asset != 'perp' or not -self.position(symbol) <= qty < 0:
                raise ValueError('invalid forced reduction')
        elif not order or order['symbol'] != symbol or qty * order['qty'] <= 0 or abs(qty) > abs(order['qty']):
            raise ValueError('invalid fill quantity or order')
        elif 'terminal' in order and order['filled'] + abs(qty) > order['terminal']:
            raise ValueError('fill exceeds terminal cumulative quantity')
        valid_price(event['price'], self.market.tick)
        fee = number(event['fee'], 'fee')
        settlement(event.get('settle_at'))
        owners = self.positions.setdefault(symbol, {})
        allocation = split(qty, order['owners'] if oid is not None else owners)
        self.market.post(self, symbol, qty, D(event['price']), event)
        charges = split_amount(fee, {k: abs(q) for k, q in allocation.items()})
        for key, amount in allocation.items():
            self.flows[key] = (self.flows.get(key, D(0)) - amount * D(event['price']) * self.market.unit
                               - charges.get(key, 0))
            owners[key] = owners.get(key, 0) + amount
            if order:
                order['owners'][key] -= abs(amount)
        if order:
            if 'allocation_seq' in event:
                order['allocation_seq'] = event['allocation_seq']
            order['filled'] += abs(qty)
            order['qty'] -= qty
            if not order['qty'] or order.get('terminal') == order['filled']:
                del self.pending[oid]
        self.cash -= D(event['fee'])
        self.fees += D(event['fee'])

    def dispatchable(self, order):
        symbol = order['symbol']
        if order['qty'] > 0:
            if self.available < 0:
                return False
            return not any(o['symbol'] == symbol and o['qty'] < 0 and D(o['limit']) <= D(order['limit'])
                           for o in self.pending.values())
        # Pending buys cannot cover a reduction. Every outstanding sale may still fill.
        if not order['qty'] or sum(order['owners'].values()) != -order['qty']:
            return False
        remaining = self.positions.get(symbol, {}).copy()
        for o in self.pending.values():
            if o['symbol'] == symbol and o['qty'] < 0:
                for owner, lots in o['owners'].items():
                    remaining[owner] = remaining.get(owner, 0) - lots
        return all(lots >= 0 for lots in remaining.values())

    @staticmethod
    def validate_targets(targets):
        for owner, qty in targets.items():
            if not _integer(qty):
                raise ValueError(f'{owner}: expected integer quantity')

    @ledger_context()
    def plan(self, symbol, targets, available, tif, end, send_before):
        self.validate_targets(targets)
        orders = [o for o in self.pending.values() if o['symbol'] == symbol
                  and not (available < 0 and o['status'] == 'READY' and o['qty'] > 0)]
        if any(o['status'] != 'LIVE' for o in orders):
            return None
        held = self.positions.get(symbol, {})
        delta = _deltas(held, targets, orders)
        sign = -1 if any(v < 0 for v in delta.values()) else 1
        if any(sign * o['qty'] < 0 for o in orders):
            return None
        demand = {k: abs(v) for k, v in delta.items() if v * sign > 0}
        price = self.marks[symbol].quantize(self.market.tick)
        return self._priced(symbol, demand, sign, price, available, tif, end, send_before)[0]

    def validate_intent(self, qty, limit):
        if not _integer(qty) or not qty:
            raise ValueError('expected nonzero signed lots')
        price = valid_price(limit, self.market.tick, 'limit')
        if price != price.quantize(self.market.tick):
            raise ValueError('off-tick limit')
        return price.quantize(self.market.tick)

    @ledger_context()
    def independent(self, owner, symbol, qty, price, available, tif, end, deadline, staged):
        related = [o for o in (*self.pending.values(), *staged) if o['symbol'] == symbol]
        if any(o['qty'] * qty < 0 and (price - D(o['limit'])) * qty >= 0
               and not (available < 0 and qty < 0 and o['status'] == 'READY') for o in related):
            return None, 'crossing'
        held = self.positions.get(symbol, {}).get(owner, 0)
        if qty < 0 and held + qty < sum(o['owners'].get(owner, 0) for o in related if o['qty'] < 0):
            return None, 'sellable'
        return self._priced(symbol, {owner: abs(qty)}, 1 if qty > 0 else -1,
                            price, available, tif, end, deadline, exact=True)

    def _priced(self, symbol, demand, sign, price, available, tif, end, send_before, *, exact=False):
        notional = self.market.unit * price
        fee = (notional * RATE).quantize(D('.01'), rounding=ROUND_CEILING)
        reserve = fee
        qty = sum(demand.values())
        if sign > 0:
            reserve += (notional / self.market.leverage).quantize(D('.01'), rounding=ROUND_CEILING)
            affordable = int(available / reserve)
            if not exact:
                qty = min(qty, affordable)
            if qty * notional < self.market.minimum:
                return None, 'minimum'
            if qty > affordable:
                return None, 'funds'
        if qty <= 0:
            return None, 'funds'
        return dict(symbol=symbol, owners=split(qty, demand), qty=sign * qty, filled=0, limit=str(price),
                    reserve=str(reserve), reduce_only=sign < 0 and self.market.leverage > 1,
                    send_before=send_before, tif=tif, end=end, status='READY'), None


    @ledger_context()
    def apply(self, e):
        self._apply(e)

    def _apply(self, e):
        a = self
        kind = e['kind']
        oid = e.get('oid')
        if kind == 'opening':
            a.cash = D(e['cash'])
            if 'simulation_id' in e:
                a.simulation_id = e['simulation_id']
        elif kind == 'account_control':
            a.control = e['state']
            a.control_time = e['time']
        elif kind == 'mark':
            a.time = e['time']
            a.marks[e['symbol']] = D(e['price'])
            a.unsettled = [v for v in a.unsettled if v[0] > a.time]
        elif kind == 'decision':
            a.decision_time = e['time']
            a.state.update(e.get('states', {}))
            for key, owner in e.get('cancels', {}).items():
                a.pending[key]['cancel_requested'] = owner
            for key, order in e['orders'].items():
                a.pending[key] = dict(order, owners=order['owners'].copy())
        elif kind == 'sending':
            a.pending[oid]['status'] = 'UNKNOWN'
            if 'attempt' in e:
                a.pending[oid]['attempt'] = e['attempt']
        elif kind == 'order_observation':
            a.pending[oid].setdefault('observations', []).append(e['candidate'])
        elif kind == 'cancel_attempt':
            a.pending[oid].pop('cancel_requested', None)
            a.pending[oid]['cancel_id'] = e['cancel_id']
        elif kind in ('cancel_rejected', 'cancel_not_accepted'):
            order = a.pending.get(oid)
            if order and order.get('cancel_id') == e['cancel_id']:
                del order['cancel_id']
        elif kind == 'not_accepted':
            order = a.pending[oid]
            if order['status'] != 'UNKNOWN' or order['attempt'] != e['proof']['attempt']:
                raise ValueError('non-acceptance does not match pending submission')
            del a.pending[oid]
        elif kind == 'accept':
            if oid in a.pending:
                order = a.pending[oid]
                if 'accepted_at' not in order:
                    a.count += 1
                order.update(remote=e.get('remote'), accepted_at=e.get('accepted_at'))
                # Only independent acceptance can make an observation relevant.
                # A bare acceptance timestamp cannot establish a different submission.
                for candidate in order.pop('observations', ()):
                    if (type(candidate['remote']) is type(order['remote'])
                            and candidate['remote'] == order['remote']):
                        order['observed_lots'] = max(order.get('observed_lots', 0), candidate['lots'])
                if 'terminal' not in order:
                    order['status'] = 'LIVE'
        elif kind == 'terminal':
            if oid in a.pending:
                order = a.pending[oid]
                cumulative = e['cumulative']
                filled = order['filled']
                if not _integer(cumulative) or not filled <= cumulative <= filled + abs(order['qty']):
                    raise ValueError('invalid terminal cumulative quantity')
                if cumulative < order.get('observed_lots', 0):
                    raise ValueError('terminal contradicts observed executions')
                if cumulative < order.get('terminal', filled):
                    raise ValueError('terminal cumulative regression')
                if filled == cumulative:
                    del a.pending[oid]
                else:
                    order.update(terminal=cumulative, status='AWAITING_FILLS', terminal_evidence=terminal_evidence(e))
        elif kind == 'fill':
            a._post(e)
        elif kind == 'action':
            state = e['state']
            a.actions[state['terms']['id']] = state
            if 'shares' in e:
                a.positions[e['symbol']] = e['shares'].copy()
            for owner, change in e.get('cash', {}).items():
                a.cash += D(change)
                a.flows[owner] = a.flows.get(owner, D(0)) + D(change)
        elif kind == 'funding' and 'income' in e:
            a.market.activity(a, e)
            for owner, credit in e['allocations'].items():
                a.flows[owner] = a.flows.get(owner, D(0)) + D(credit)
        elif kind not in ('duplicate', 'funding_notice'):
            if kind == 'dividend':
                a.legacy_dividends[e['symbol']] = True
            before = a.cash
            a.market.activity(a, e)
            change = a.cash - before
            # A legacy cash adjustment without holdings has no owner evidence.
            if change and (abs(change) >= CENT or a.position(e['symbol'])):
                for owner, share in split_amount(change, a.positions[e['symbol']]).items():
                    a.flows[owner] = a.flows.get(owner, D(0)) + share
        if 'seq' in e:
            a.remote_cursor = e['seq']


class SinglePool(Pool):
    @property
    def market(self):
        return WholeContracts if self.asset == 'perp' else Alpaca

    @ledger_context()
    def reservation(self, order):
        # These orders round margin once per outstanding order rather than per lot.
        return (money(max(order['qty'], 0) * D(order['limit']) / self.market.leverage)
                + abs(order['qty']) * D(order['fee']))


class Account:
    """Flat view of one symbol for legacy weights and replay traces."""
    def __init__(self, asset, cash=10000):
        self.pool = SinglePool(asset, cash)
        self.pool.initial = D(cash)
        self.seen = set()

    def __getattr__(self, key):
        return getattr(object.__getattribute__(self, 'pool'), key)

    @property
    def state(self):
        return self.pool.state

    @state.setter
    def state(self, value):
        self.pool.state = value

    @property
    def positions(self):
        return self.pool.positions.get(self.asset, {})

    @property
    def price(self):
        return self.marks.get(self.asset, D(0))

    @property
    def basis(self):
        return self.cost.get(self.asset, D(0)) if self.asset == 'perp' else D(0)

    @property
    def leverage(self):
        return self.market.leverage

    @property
    def position(self):
        return self.pool.position(self.asset)

    @property
    @ledger_context()
    def nav(self):
        return self._nav()

    def _nav(self):
        return self.initial + sum(self.flows.values()) + self.position * self.price

    @property
    @ledger_context()
    def margin(self):
        return self.market.balances(self.pool)[1]

    @property
    @ledger_context()
    def available(self):
        return self._available(self._nav() if self.asset == 'perp' else self.cash, self.margin, self.reserved)

    def _available(self, equity, margin, reserved):
        return equity - margin - reserved

    @property
    def count(self):
        return self.pool.count

    @count.setter
    def count(self, value):
        self.pool.count = value

    def order(self, oid, qty, limit, owners=None, fee='0', reduce_only=False, expires_at=None, *, send_before=None, tif='GTC'):
        if reduce_only and (qty >= 0 or -qty > self.position):
            raise ValueError('reduce-only would increase exposure')
        order = dict(symbol=self.asset, qty=qty, limit=str(limit), owners=owners or {oid: abs(qty)},
                     fee=str(fee), status='READY', reduce_only=reduce_only, filled=0,
                     send_before=expires_at if send_before is None else send_before, tif=tif)
        self.pool.apply(dict(kind='decision', time=self.time, orders={oid: order}))

    @ledger_context()
    def fill(self, oid, fid, qty, price, fee):
        if fid not in self.seen:
            self.pool._post(dict(oid=oid, symbol=self.asset, qty=qty, price=price, fee=fee))
            self.seen.add(fid)

    def cancel(self, oid):
        self.apply(dict(kind='cancel', oid=oid))

    @ledger_context()
    def mark(self, price, time, funding=0):
        self._mark(price, time, funding)

    def _mark(self, price, time, funding=0, preposted=0):
        self.pool._apply(dict(kind='mark', symbol=self.asset, time=time, price=str(price)))
        if funding and self.asset == 'perp':
            position = self.position - preposted
            if not position:
                return
            charge = money(position * self.price * D(str(funding)))
            self.pool._apply(dict(kind='funding', symbol=self.asset, amount=str(charge)))

    @ledger_context()
    def apply(self, event):
        kind = event['kind']
        if kind == 'decision':
            self.state = event['state']
            if event['order']:
                order = event['order']
                if 'owners' not in order:
                    order = dict(order, owners={'risk': abs(order['qty'])})
                self.order(**order)
        elif kind == 'mark':
            self._mark(event['price'], event['time'], event.get('funding', 0), event.get('preposted', 0))
        else:
            if kind == 'cancel':
                event = dict(event, kind='terminal', cumulative=self.pending.get(event['oid'], {}).get('filled', 0))
            elif kind == 'fill':
                event = dict(event, symbol=self.asset)
            self.pool._apply(event)

    @ledger_context()
    def snapshot(self):
        nav, margin, reserved = self._nav(), self.margin, self.reserved
        available = self._available(nav if self.asset == 'perp' else self.cash, margin, reserved)
        result = dict(cash=str(self.cash), nav=str(nav), margin=str(margin), reserved=str(reserved),
                      available=str(available), fees=str(self.fees), funding=str(self.funding),
                      position=str(self.position))
        result.update(orders=self.count, positions=self.positions.copy(),
                      pnl={k: str(v + self.positions[k] * self.price) for k, v in self.flows.items()},
                      risk='UNKNOWN' if any(o['status'] in ('UNKNOWN', 'AWAITING_FILLS') for o in self.pending.values())
                      else 'DEFICIT' if available < 0 else 'OK')
        return result


@ledger_context()
def plan(account, targets):
    if not targets or account.price <= 0 or any(
            o['status'] in ('UNKNOWN', 'AWAITING_FILLS') for o in account.pending.values()):
        return None
    desired = {}
    for owner, target in targets.items():
        if error := unsupported(target, account.asset):
            raise ValueError(f'{owner}: {error}')
        desired[owner] = (target['quantity'] if target.get('kind') == 'position' else
                          int(account.nav * D(str(target['weight'])) / account.price))
    orders = list(account.pending.values())
    if account.available < 0:
        orders = [o for o in orders if not (o['status'] == 'READY' and o['qty'] > 0)]
    delta = _deltas(account.positions, desired, orders)
    # Do not cross policies internally: sell settled inventory before competing buys.
    sign = -1 if any(v < 0 for v in delta.values()) else 1
    if any(o['qty'] * sign < 0 for o in orders):
        return None
    demand = {k: abs(v) for k, v in delta.items() if v * sign > 0}
    price = money(account.price * (1 + sign * D('0.002')))
    fee = money(price * RATE) + CENT
    qty = sum(demand.values())
    if sign > 0:
        qty = min(qty, int(account.available / (price / account.leverage + fee)))
    if qty <= 0 or (account.asset == 'perp' and qty * price < 5 and sign > 0):
        return None
    return dict(oid=f'{account.asset}-{account.time}', qty=sign * qty, limit=str(price),
                owners=split(qty, demand), fee=str(fee), reduce_only=sign < 0 and account.asset == 'perp',
                send_before=min(t['expires_at'] for t in targets.values()), tif='GTC')
