"""Offline, single-writer, version-bound strategy instances on a Portfolio."""
from copy import deepcopy
import json

from fl2.amounts import ledger_context
from fl2.portfolio import Portfolio
from fl2.simulation import instances, _readonly


class _BoundPortfolio(Portfolio):
    def _clock(self, now):
        return max(super()._clock(now), getattr(self.account, 'binding_time', -1))

    def apply(self, event):
        if event['kind'] == 'binding':
            # Pool attributes travel through the existing journal checkpoint.
            # A switch constrains future slots but consumes no decision slot.
            self.account.binding_time = event.get('time', -1)
            self.account.state.update(event['states'])
        else:
            super().apply(event)


_NAMES = {'model', 'sample', 'unit', 'horizon', 'measure', 'quantity'}


def _binding(version, function, state, inputs):
    if type(version) is not int or version < 1 or not callable(function):
        raise ValueError('positive integer version and strategy callback required')
    binding = dict(version=version, state=json.loads(json.dumps(state, allow_nan=False)))
    if not isinstance(inputs, dict) or inputs.keys() - _NAMES - {'model_version', 'revision', 'requires_forecast'}:
        raise ValueError('invalid forecast selectors')
    if any(not isinstance(inputs[k], str) or not inputs[k] for k in inputs.keys() & _NAMES):
        raise ValueError('nonempty forecast selector required')
    for key, minimum in (('model_version', 1), ('revision', 0)):
        if key in inputs and (type(inputs[key]) is not int or inputs[key] < minimum):
            raise ValueError(f'invalid {key}')
    if type(inputs.get('requires_forecast', False)) is not bool:
        raise ValueError('boolean requires_forecast required')
    if inputs:
        if not inputs.get('requires_forecast', 'model_version' in inputs):
            raise ValueError('declare requires_forecast or model_version; use {} for no forecast')
        binding['inputs'] = inputs.copy()
    return binding


class Host:
    def __init__(self, root, asset, strategies, cash=10000, *, inputs=None, adapter=None):
        self._installed = dict(strategies)
        if not strategies or any(not isinstance(k, str) or not k for k in strategies):
            raise ValueError('named strategy instances required')
        inputs = {} if inputs is None else inputs
        if not isinstance(inputs, dict) or inputs.keys() - self._installed.keys():
            raise ValueError('inputs must be keyed by installed instance')
        self.unavailable = {}
        bindings = {k: _binding(v, f, {}, inputs.get(k, {})) for k, (v, f) in self._installed.items()}
        self.portfolio = p = _BoundPortfolio(root, asset, cash, adapter=adapter)
        try:
            saved = p.account.state
            if not saved and p.account.decision_time == -1:
                p.append(dict(kind='binding', states=bindings))
            elif saved.keys() != bindings.keys() or any(
                    saved[k]['version'] != b['version'] or saved[k].get('inputs') != b.get('inputs')
                    for k, b in bindings.items()):
                raise ValueError('installed instances differ from durable bindings')
            self._decide = instances(self._installed, self._unavailable)
        except BaseException:
            p.close()
            raise

    def _unavailable(self, owner, reason):
        if reason in ('missing', 'incompatible version'):
            raise ValueError(f'{owner}: {reason}')
        self.unavailable[owner] = reason

    def __enter__(self):
        return self

    def close(self):
        self.portfolio.close()

    def __exit__(self, *args):
        self.close()

    def pause(self, owner, now):
        self._set_paused(owner, now, True)

    def resume(self, owner, now):
        self._set_paused(owner, now, False)

    def _set_paused(self, owner, now, paused, *, schedule=None):
        p = self.portfolio
        if owner not in self._installed or type(now) is not int or now < p._clock(now):
            raise ValueError('existing instance and nondecreasing integer control time required')
        binding = p.account.state[owner].copy()
        # A new pause, even while paused, supersedes the prior scheduled release.
        binding.pop('pause_schedule', None)
        if paused:
            binding['paused'] = True
            if schedule is not None:
                binding['pause_schedule'] = schedule
        else:
            binding.pop('paused', None)
        p.append(dict(kind='binding', time=now, states={owner: binding}))

    def switch(self, owner, version, function, now, *, state, inputs=None):
        p = self.portfolio
        if type(now) is not int:
            raise ValueError('integer switch time required')
        if owner not in self._installed or self._installed[owner][0] == version:
            raise ValueError('switch requires an existing owner and different version')
        if p.account.state[owner].get('paused'):
            raise ValueError(f'{owner}: resume before switching a paused instance')
        if inputs is None:
            inputs = p.account.state[owner].get('inputs', {})
        binding = _binding(version, function, state, inputs)
        if now < p._clock(now) or not p.resume(now):
            raise ValueError('reconciliation required before switch')
        if any(o['owners'].get(owner, 0) for o in p.account.pending.values()):
            raise ValueError(f'{owner}: pending order blocks switch')
        if 'order_cut' in p.account.state[owner]:
            binding['order_cut'] = p.account.state[owner]['order_cut']
        p.append(dict(kind='binding', time=now, states={owner: binding}))
        self._installed[owner] = version, function
        self._decide = instances(self._installed, self._unavailable)

    def order_view(self, owner):
        """Read this instance's independent orders without acknowledging changes.

        Set callback.order_view = True to receive context['order_view'] and
        acknowledge the Pool cut atomically with a successful decision.
        qty is signed unposted quantity; missing_fills is an unsigned lot count.
        """
        p = self.portfolio
        saved = p.account.state[owner].get('order_cut', {})
        cursor = saved.get('cursor', 0)
        known = saved.get('known', {}).copy()
        changes, results = [], []
        for cursor, body in p.db.execute('SELECT seq,body FROM events WHERE seq>? ORDER BY seq', (cursor,)):
            event = json.loads(body)
            kind = event['kind']
            if kind == 'decision':
                results.extend(dict(item, seq=cursor, time=event['time'])
                               for item in event.get('order_results', {}).get(owner, ()))
                for oid, order in event['orders'].items():
                    if 'intent' in order and owner in order['owners']:
                        known[oid] = (order['intent'], order['symbol'])
                continue
            oid = event.get('oid')
            if oid not in known or kind not in ('fill', 'terminal', 'cancel_attempt', 'cancel_rejected', 'cancel_not_accepted', 'not_accepted'):
                continue
            key, symbol = known[oid]
            fields = ('fid', 'qty', 'price', 'fee', 'executed_at', 'reason', 'cumulative', 'ended_at', 'cancel_id', 'observed_ns')
            changes.append(dict(seq=cursor, oid=oid, key=key, symbol=symbol, kind=kind,
                                **{k: event[k] for k in fields if k in event}))
        pending = {}
        for oid, order in p.account.pending.items():
            if 'intent' not in order or owner not in order['owners']:
                continue
            pending[oid] = dict(key=order['intent'], symbol=order['symbol'], limit=order['limit'],
                                qty=order['qty'], filled=order['filled'], status=order['status'],
                                canceling='cancel_id' in order or 'cancel_requested' in order, terminal=order.get('terminal'),
                                missing_fills=order.get('terminal', order['filled']) - order['filled'])
        return _readonly(dict(cursor=cursor, pending=pending, changes=changes, results=results))

    @ledger_context()
    def tick(self, now, ticks, *, due=None, forecast=None):
        """Consume one UTC-second slot; due selects instances, not market processing."""
        self.unavailable.clear()
        if due is not None and (not isinstance(due, (set, frozenset)) or not due.issubset(self._installed)):
            raise ValueError('due must be a set of installed instances')
        p = self.portfolio
        account = p.account
        if type(now) is not int:
            raise ValueError('integer slot required')
        if account.control != 'RUNNING':
            return False
        if now <= account.decision_time or now < p._clock(now):
            p.resume(now)
            return False
        # Exchange.trade is idempotent at a given timestamp. Match old orders
        # first so callbacks observe the same balances used by minute().
        p._check_tail(p.venue)
        p._advance(now, ticks)
        if not p.resume(now):
            return False
        # Omit inactive owners entirely: zero targets would liquidate their holdings.
        active = {k: account.state[k] for k in self._installed
                  if (due is None or k in due) and not account.state[k].get('paused')}
        package = dict(instances={k: dict(version=b['version'], **b.get('inputs', {})) for k,b in active.items()},
                       market=_readonly(ticks), account=_readonly(account.snapshot()))
        for owner, config in package['instances'].items():
            if getattr(self._installed[owner][1], 'order_view', False):
                config['order_view'] = self.order_view(owner)
        decisions, states = self._decide(account.asset, now, forecast, deepcopy(active), package)
        # instances returns fresh version/state pairs for successful callbacks.
        for owner, binding in active.items():
            view = package['instances'][owner].get('order_view')
            if view is not None and owner not in self.unavailable:
                states[owner]['order_cut'] = dict(cursor=view['cursor'], known={
                    oid: [o['key'], o['symbol']] for oid, o in view['pending'].items()})
            elif 'order_cut' in binding:
                states[owner]['order_cut'] = binding['order_cut']
            if 'inputs' in binding:
                states[owner]['inputs'] = binding['inputs']
        targets, intents, cancels = {}, {}, {}
        for owner, target in decisions.items():
            if 'orders' in target or 'cancel_oids' in target:
                if 'quantity' in target:
                    raise ValueError('choose orders or target quantity')
                intents[owner] = target.get('orders', ())
                requested = target.get('cancel_oids', ())
                if not isinstance(requested, (list, tuple)):
                    raise ValueError('expected a sequence of order IDs')
                for oid in requested:
                    if not isinstance(oid, str) or not oid:
                        raise ValueError('expected an order ID')
                    if oid in cancels and cancels[oid] != owner:
                        raise ValueError(f'{owner}: foreign cancellation')
                    cancels[oid] = owner
                continue
            symbol = target['symbol']
            if symbol not in ticks:
                raise ValueError(f'{owner}: missing symbol quote')
            targets.setdefault(symbol, {})[owner] = target['quantity']
        return p.minute(now, ticks, targets, states=states, intents=intents, cancels=cancels)
