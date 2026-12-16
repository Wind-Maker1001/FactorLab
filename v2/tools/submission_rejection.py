"""Offline conversion of one authenticated submission's HTTP exchanges."""
from decimal import Decimal, InvalidOperation

import alpaca_audit as equity
from unknown_audit import _scope, _native
import usdm_audit as futures


_STOCK = frozenset('client_order_id symbol id side qty filled_qty filled_avg_price type time_in_force '
                   'limit_price submitted_at created_at updated_at status extended_hours asset_class '
                   'failed_at filled_at canceled_at expired_at'.split())
_PERP = frozenset('clientOrderId symbol orderId side origQty executedQty type timeInForce price time '
                  'updateTime positionSide reduceOnly status cumQuote'.split())


def _snapshot(attempt, exchange):
    stock = attempt['venue'] == 'alpaca'
    row = exchange['body']
    remote = _native('stock' if stock else 'perp', attempt['oid'], attempt, row, attempt['lot_size'],
                     short_write=exchange['method'] == 'POST')
    state = row['status']
    if stock:
        # accepted/pending_new are not confirmations that the order is working.
        if (row.get('extended_hours', False) is not False or row.get('asset_class', 'us_equity') != 'us_equity'
                or row.get('failed_at') is not None):
            raise ValueError('unsupported equity order')
        filled = equity._shares(row, 'filled_qty')
        equity._status(row, filled, abs(attempt['qty']))
        created = equity._stamp(row['submitted_at'], 'rfc3339')
        updated = equity._stamp(row['updated_at'], 'rfc3339')
        if row.get('created_at') is not None and equity._stamp(row['created_at'], 'rfc3339') > created:
            raise ValueError('inconsistent creation time')
        for status in ('filled', 'canceled', 'expired'):
            stamp = row.get(status + '_at')
            if stamp is not None and (state != status or not created <= equity._stamp(stamp, 'rfc3339') <= updated):
                raise ValueError('inconsistent terminal evidence')
        quote = None
        last = updated
    else:
        created = equity._stamp(row['time'], 'ms')
        updated = equity._stamp(row['updateTime'], 'ms')
        last = updated + 999999
        units = futures._amount(row, 'executedQty')
        filled, remainder = divmod(units, Decimal(attempt['lot_size']))
        if remainder:
            raise ValueError('fractional execution lot')
        quote = futures._amount(row, 'cumQuote') if 'cumQuote' in row else None
        state = state.lower()
    if not remote or not attempt['attempt_ns'] <= created <= updated <= last <= exchange['observed_ns']:
        raise ValueError('unproven order snapshot')
    return remote, created, updated, state, int(filled), quote


def _acceptance(attempt, chain):
    try:
        remote, created, updated, state, filled, quote = _snapshot(attempt, chain[0])
        if len(chain) == 2:
            other, start, at, status, qty, amount = _snapshot(attempt, chain[1])
            if (other != remote or start != created or at < updated or qty < filled
                    or state not in ('new', 'partially_filled') and (status, qty) != (state, filled)
                    or quote is not None and (amount < quote or (amount == quote) != (qty == filled))):
                return None
            updated, state, filled = at, status, qty
    except (KeyError, ValueError, InvalidOperation):
        return None
    identity = {k: attempt[k] for k in ('venue', 'environment', 'account', 'symbol', 'oid')}
    result = dict(identity, kind='accept', remote=remote, accepted_at=created // 1000000000)
    if state not in ('new', 'partially_filled'):
        result['final'] = dict(reason=state, cumulative=filled, ended_at=updated // 1000000000)
    return result


def _amount(text, expected):
    try:
        return isinstance(text, str) and Decimal(text) == expected
    except InvalidOperation:
        return False


def _matches(attempt, params, stock):
    fields = dict(params)
    quantity = fields.pop('qty' if stock else 'quantity', None)
    price = fields.pop('limit_price' if stock else 'price', None)
    if not (_amount(quantity, abs(attempt['qty']) * Decimal(attempt['lot_size']))
            and _amount(price, Decimal(attempt['limit']))):
        return False
    side = 'BUY' if attempt['qty'] > 0 else 'SELL'
    if stock:
        if fields.pop('extended_hours', False) is not False:
            return False
        return not attempt['reduce_only'] and fields == dict(
            symbol=attempt['symbol'], client_order_id=attempt['oid'], side=side.lower(),
            type='limit', time_in_force=attempt['tif'].lower())
    return fields == dict(symbol=attempt['symbol'], newClientOrderId=attempt['oid'], side=side,
                          type='LIMIT', timeInForce=attempt['tif'], positionSide='BOTH',
                          reduceOnly='true' if attempt['reduce_only'] else 'false', newOrderRespType='RESULT')


class SubmissionCapture:
    """Create before POST with the source's verified scope and configured write policy.

    The transport supplies each completed exchange from this call in order, with
    its serving scope, unsigned business parameters and parsed response body.
    Never supply headers, a signed URL, or a historical order projection.
    """
    def __init__(self, attempt, verified_scope, *, get_confirmed_writes):
        self.attempt = dict(attempt)
        self.scope = _scope(verified_scope)
        self.confirm = get_confirmed_writes
        self.chain = []
        self.success = False
        self.observed = attempt['attempt_ns']
        self.valid = (self.scope is not None and self.scope == _scope(attempt)
                      and self.scope[0] in ('alpaca', 'usdm') and type(self.confirm) is bool
                      and set(attempt) == {'venue', 'environment', 'account', 'symbol', 'oid', 'attempt_ns',
                                           'qty', 'lot_size', 'limit', 'tif', 'reduce_only'})

    def response(self, serving_scope, method, path, params, status, body, observed_ns):
        if not self.valid:
            return
        self.valid = False
        if (_scope(serving_scope) != self.scope or type(observed_ns) is not int or observed_ns < self.observed
                or type(status) is not int or type(body) is not dict
                or type(params) is not dict):
            return
        stock = self.scope[0] == 'alpaca'
        if path != ('/v2/orders' if stock else '/fapi/v1/order'):
            return
        success = status == 200 or stock and status == 201
        if success:
            if ('code' in body or any(body.get(k, self.attempt[k]) != self.attempt[k]
                                      for k in ('account', 'venue', 'environment'))):
                return
            keys = _STOCK if stock else _PERP
            body = {k: v for k, v in body.items() if k in keys}
            if any(type(v) not in (str, int, bool, type(None)) for v in body.values()):
                return
        elif type(body.get('code')) is not int:
            return
        if not self.chain:
            if method != 'POST' or not _matches(self.attempt, params, stock):
                return
            # Only complete, reviewed response shapes; neither a status nor a message fragment suffices.
            if success:
                self.success = True
            elif stock:
                if not ((status == 403 and body == {'code': 42210000, 'message': 'insufficient buying power'})
                        or (status == 422 and body == {'code': 42210000, 'message': 'invalid limit price'})):
                    return
            elif status != 400 or body not in ({'code': -2019, 'msg': 'Margin insufficient'},
                                               {'code': -1013, 'msg': 'Filter failure'}):
                return
        elif (stock or not self._needs_get() or len(self.chain) != 1 or method != 'GET'
              or success != self.success
              or params != dict(symbol=self.attempt['symbol'], origClientOrderId=self.attempt['oid'])
              or not success and (status != 400 or body != {'code': -2013, 'msg': 'Order does not exist'})):
            return
        self.chain.append(dict(method=method, path=path, params=params.copy(), status=status,
                               body=body.copy(), observed_ns=observed_ns))
        if success:
            self.chain[-1]['serving_scope'] = dict(zip(('venue', 'environment', 'account'), self.scope))
        self.observed = observed_ns
        self.valid = True

    def _needs_get(self):
        return self.confirm or (self.success and self.scope[0] == 'usdm' and 'cumQuote' not in self.chain[0]['body'])

    def finish(self):
        complete = self.valid and len(self.chain) == 1 + self._needs_get()
        self.valid = False
        if not complete:
            return None
        a = self.attempt
        if self.success:
            accepted = _acceptance(a, self.chain)
            if accepted:
                accepted['submission'] = dict(attempt=a, get_confirmed_writes=self.confirm, exchanges=self.chain)
            return accepted
        return dict(venue=a['venue'], environment=a['environment'], account=a['account'],
                    symbol=a['symbol'], oid=a['oid'], attempt=a, kind='not_accepted',
                    authoritative=True, accepted=False, will_execute=False, observed_ns=self.observed,
                    evidence=dict(get_confirmed_writes=self.confirm, exchanges=self.chain))
