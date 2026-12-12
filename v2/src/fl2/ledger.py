"""Single-instrument accounts. Signed integer lots; quote-currency cash."""
from decimal import Decimal, ROUND_HALF_UP

D = Decimal
CENT = D('0.01')
RATE = D('0.0005')


def money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def split(total, weights):
    """Hamilton allocation, ties by policy name."""
    denominator = sum(weights.values())
    shares = {k: divmod(abs(total) * w, denominator) for k, w in weights.items()}
    extra = abs(total) - sum(q for q, _ in shares.values())
    winners = sorted(shares, key=lambda k: (-shares[k][1], k))[:extra]
    return {k: (q + (k in winners)) * (-1 if total < 0 else 1)
            for k, (q, _) in shares.items() if q or k in winners}


def settle(position, basis, qty, price):
    if qty > 0:
        return basis + qty * price, D(0)
    released = money(basis * -qty / position)
    return basis - released, -qty * price - released


class Account:
    def __init__(self, asset, cash=10000):
        self.asset = asset
        self.initial = D(cash)
        self.cash = self.initial
        self.basis = D(0)
        self.price = D(0)
        self.fees = self.funding = D(0)
        self.positions = {}
        self.flows = {}
        self.pending = {}
        self.seen = set()
        self.count = 0
        self.state = {}
        self.time = -1
        self.remote_cursor = 0

    @property
    def leverage(self):
        return 3 if self.asset == 'perp' else 1

    @property
    def position(self):
        return sum(self.positions.values())

    @property
    def nav(self):
        return self.initial + sum(self.flows.values()) + self.position * self.price

    @property
    def margin(self):
        return money(self.position * self.price / 3) if self.asset == 'perp' else D(0)

    @property
    def reserved(self):
        return sum((money(max(o['qty'], 0) * D(o['limit']) / self.leverage)
                    + abs(o['qty']) * D(o['fee']) for o in self.pending.values()), D(0))

    @property
    def available(self):
        equity = self.nav if self.asset == 'perp' else self.cash
        return equity - self.margin - self.reserved

    def order(self, oid, qty, limit, owners=None, fee='0', reduce_only=False, expires_at=None, *, send_before=None, tif="GTC"):
        if reduce_only and (qty >= 0 or -qty > self.position):
            raise ValueError('reduce-only would increase exposure')
        self.pending[oid] = dict(qty=qty, limit=str(limit), owners=dict(owners) if owners else {'risk': abs(qty)},
                                 fee=str(fee), status='READY', reduce_only=reduce_only,
                                 send_before=expires_at if send_before is None else send_before, tif=tif)

    def fill(self, oid, fid, qty, price, fee):
        if fid in self.seen:
            return
        order = self.pending[oid]
        if not (0 < qty / order['qty'] <= 1):
            raise ValueError('invalid fill quantity')
        self.seen.add(fid)
        price, fee = D(price), D(fee)
        if self.asset == 'perp':
            self.basis, realized = settle(self.position, self.basis, qty, price)
            self.cash += realized
        allocations = split(qty, order['owners'])
        charges = split(int(fee / CENT), {k: abs(q) for k, q in allocations.items()})
        for k, q in allocations.items():
            self.positions[k] = self.positions.get(k, 0) + q
            self.flows[k] = self.flows.get(k, D(0)) - q * price - charges.get(k, 0) * CENT
            order['owners'][k] -= abs(q)
        self.fees += fee
        self.cash -= fee
        if self.asset == 'stock':
            self.cash -= qty * price
        order['qty'] -= qty
        if not order['qty']:
            del self.pending[oid]

    def cancel(self, oid):
        self.pending.pop(oid, None)

    def mark(self, price, time, funding=0):
        self.price = D(str(price))
        self.time = time
        if funding and self.asset == 'perp' and self.position:
            charge = money(self.position * self.price * D(str(funding)))
            self.funding += charge
            self.cash -= charge
            for k, cents in split(int(charge / CENT), self.positions).items():
                self.flows[k] -= cents * CENT

    def snapshot(self):
        result = {k: str(getattr(self, k)) for k in
                  ('cash', 'nav', 'margin', 'reserved', 'available', 'fees', 'funding', 'position')}
        result.update(orders=self.count, positions=self.positions.copy(),
                      pnl={k: str(v + self.positions[k] * self.price) for k, v in self.flows.items()},
                      risk='UNKNOWN' if any(o['status'] == 'UNKNOWN' for o in self.pending.values())
                      else 'DEFICIT' if self.available < 0 else 'OK')
        return result


def plan(account, targets):
    if not targets or account.price <= 0 or any(
            o['status'] == 'UNKNOWN' for o in account.pending.values()):
        return None
    pending = {k: sum((1 if o['qty'] > 0 else -1) * o['owners'].get(k, 0)
                      for o in account.pending.values()) for k in targets}
    delta = {k: int(account.nav * D(str(t['weight'])) / account.price)
             - account.positions.get(k, 0) - pending[k] for k, t in targets.items()}
    # Do not cross policies internally: sell settled inventory before competing buys.
    sign = -1 if any(v < 0 for v in delta.values()) else 1
    if any(o['qty'] * sign < 0 for o in account.pending.values()):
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
