"""Offline, single-writer, version-bound strategy instances on a Portfolio."""
from copy import deepcopy
import json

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


def _unavailable(owner, reason):
    raise ValueError(f'{owner}: {reason}')


def _binding(version, function, state):
    if type(version) is not int or version < 1 or not callable(function):
        raise ValueError('positive integer version and strategy callback required')
    return dict(version=version, state=json.loads(json.dumps(state, allow_nan=False)))


class Host:
    def __init__(self, root, asset, strategies, cash=10000):
        self._installed = dict(strategies)
        if not strategies or any(not isinstance(k, str) or not k for k in strategies):
            raise ValueError('named strategy instances required')
        bindings = {k: _binding(v, f, {}) for k, (v, f) in self._installed.items()}
        self.portfolio = p = _BoundPortfolio(root, asset, cash)
        try:
            saved = p.account.state
            if not saved and p.account.decision_time == -1:
                p.append(dict(kind='binding', states=bindings))
            elif {k: v['version'] for k,v in saved.items()} != {k: v['version'] for k,v in bindings.items()}:
                raise ValueError('installed instances differ from durable bindings')
            self._decide = instances(self._installed, _unavailable)
        except BaseException:
            p.close()
            raise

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

    def _set_paused(self, owner, now, paused):
        p = self.portfolio
        if owner not in self._installed or type(now) is not int or now < p._clock(now):
            raise ValueError('existing instance and nondecreasing integer control time required')
        binding = p.account.state[owner].copy()
        if paused:
            binding['paused'] = True
        else:
            binding.pop('paused', None)
        p.append(dict(kind='binding', time=now, states={owner: binding}))

    def switch(self, owner, version, function, now, *, state):
        p = self.portfolio
        if type(now) is not int:
            raise ValueError('integer switch time required')
        if owner not in self._installed or self._installed[owner][0] == version:
            raise ValueError('switch requires an existing owner and different version')
        if p.account.state[owner].get('paused'):
            raise ValueError(f'{owner}: resume before switching a paused instance')
        binding = _binding(version, function, state)
        if now < p._clock(now) or not p.resume(now):
            raise ValueError('reconciliation required before switch')
        if any(o['owners'].get(owner, 0) for o in p.account.pending.values()):
            raise ValueError(f'{owner}: pending order blocks switch')
        p.append(dict(kind='binding', time=now, states={owner: binding}))
        self._installed[owner] = version, function
        self._decide = instances(self._installed, _unavailable)

    def tick(self, now, ticks, *, due=None):
        """Consume one UTC-second slot; due selects instances, not market processing."""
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
        p.venue.trade(now, ticks)
        if not p.resume(now):
            return False
        # Omit inactive owners entirely: zero targets would liquidate their holdings.
        active = {k: account.state[k] for k in self._installed
                  if (due is None or k in due) and not account.state[k].get('paused')}
        package = dict(instances={k: dict(version=b['version']) for k,b in active.items()},
                       market=_readonly(ticks), account=_readonly(account.snapshot()))
        decisions, states = self._decide(account.asset, now, None, deepcopy(active), package)
        targets = {}
        for owner, target in decisions.items():
            symbol = target['symbol']
            if symbol not in ticks:
                raise ValueError(f'{owner}: missing symbol quote')
            targets.setdefault(symbol, {})[owner] = target['quantity']
        return p.minute(now, ticks, targets, states=states)
