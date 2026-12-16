import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fl2.host import Host


def ticks(volume):
    return {'X': dict(price=100, volume=volume, tradable=True)}


def strategy(asset, now, forecast, state, config):
    owner = config['instance']
    state.setdefault('slots', []).append(now)
    return {owner: dict(symbol='X', quantity=3 if owner=='A' else 2, expires_at=now+60)}, state


INSTALLED = {'A': (1, strategy), 'B': (1, strategy)}


def comparable(p):
    # Independently created synthetic venues issue different UUIDs.
    facts = list(p.venue.facts(0))
    for field in ('remote','fid'):
        ids = {}
        for event in facts:
            if field in event:
                event[field] = ids.setdefault(event[field],len(ids))
    return json.loads(p.dump()), facts


def crash(point):
    with Host(Path.cwd(), 'stock', INSTALLED) as host:
        p = host.portfolio
        if point == 'decision':
            append = p.append
            def stop(event):
                append(event)
                if event['kind']=='decision':
                    os._exit(37)
            p.append = stop
        host.tick(60, ticks(5))
        if point == 'fill':
            p.checkpoint()
            p.venue.trade(120,ticks(5))
            os._exit(37)


class Continuous(unittest.TestCase):
    def directory(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name)

    def test_callback_context(self):
        from decimal import Decimal, Inexact, ROUND_DOWN, getcontext, localcontext, setcontext

        def decide(asset, now, forecast, state, config):
            if config['instance'] == 'A':
                if replace:
                    setcontext(getcontext().copy())
                getcontext().prec = 5
                getcontext().rounding = ROUND_DOWN
                if fail:
                    raise RuntimeError('policy failed')
                return {}, state
            qty = 1 + int(Decimal(1) / 7 * 7 + Decimal('0.000001'))
            getcontext().traps[Inexact] = True
            return {'B': dict(symbol='X', quantity=qty, expires_at=now+60)}, state

        for asset, price, cash in [('stock', '100.01', '9799.88'), ('perp', '9999.9', '9999.99')]:
            for replace in (False, True):
                with self.subTest(asset=asset, replace=replace), localcontext(prec=19) as outer:
                    with Host(self.directory(), asset, {k: (1, decide) for k in 'AB'}) as h:
                        row = {'X': dict(price=price, volume=3, tradable=True)}
                        fail = True
                        with self.assertRaisesRegex(RuntimeError, 'policy failed'):
                            h.tick(60, row)
                        self.assertIs(getcontext(), outer)
                        self.assertFalse(h.portfolio.account.pending)
                        fail = False
                        self.assertTrue(h.tick(60, row))
                        order, = h.portfolio.account.pending.values()
                        self.assertEqual(order['owners'], {'B': 2})
                        self.assertTrue(h.tick(120, row))
                        self.assertEqual(h.portfolio.account.positions['X'], {'B': 2})
                        self.assertEqual(h.portfolio.account.cash, Decimal(cash))
                        self.assertIs(getcontext(), outer)
                        self.assertEqual(outer.prec, 19)

    def test_validator_context(self):
        from decimal import getcontext, localcontext
        from unittest.mock import patch
        from fl2.simulation import instances

        def validate(asset, current):
            getcontext().prec = 4
            raise ValueError('invalid forecast')

        def unavailable(owner, reason):
            self.assertEqual((owner, getcontext().prec), ('A', 28))
            getcontext().prec = 5

        def decide(asset, now, forecast, state, config):
            return {}, getcontext().prec

        decide.validate_forecast = validate
        run = instances({k: (1, decide) for k in 'AB'}, unavailable)
        configs = {'A': dict(version=1, requires_forecast=True), 'B': dict(version=1)}
        with localcontext(prec=19) as outer, patch('fl2.simulation.select', return_value=({}, None)):
            _, states = run('stock', 60, {}, {}, dict(instances=configs, market={}, account={}))
            self.assertEqual(states, {'B': dict(version=1, state=28)})
            self.assertEqual(outer.prec, 19)

    def test_direct_policy_context(self):
        from decimal import getcontext, localcontext, setcontext
        from fl2.simulation import Account, decision

        def decide(*args):
            setcontext(getcontext().copy())
            getcontext().prec = 4
            if fail:
                raise RuntimeError('policy failed')
            return {}, {}

        account = Account('stock')
        account.mark(100, 60)
        row = dict(time=60, price=100, volume=1, tradable=True)
        with localcontext(prec=19) as outer:
            fail = True
            with self.assertRaisesRegex(RuntimeError, 'policy failed'):
                decision(account, row, None, {}, decide)
            self.assertIs(getcontext(), outer)
            fail = False
            decision(account, row, None, {}, decide)
            self.assertIs(getcontext(), outer)

    def test_writer_default_context(self):
        script = '''
import decimal, sys
from pathlib import Path
decimal.DefaultContext.prec = 5
decimal.DefaultContext.rounding = decimal.ROUND_DOWN
decimal.DefaultContext.traps[decimal.Inexact] = True
decimal.DefaultContext.traps[decimal.InvalidOperation] = False
sys.path.insert(0, sys.argv[1])
from fl2.host import Host
from fl2.amounts import ledger_context
with ledger_context():
    assert decimal.getcontext().traps[decimal.InvalidOperation]
def decide(asset, now, forecast, state, config):
    return {'A': dict(symbol='X', quantity=1, expires_at=now+60)}, state
with Host(Path.cwd(), 'stock', {'A': (1, decide)}) as h:
    for now in (60, 120):
        assert h.tick(now, {'X': dict(price='100.01', volume=1, tradable=True)})
    assert h.portfolio.account.cash == decimal.Decimal('9899.94')
    h.portfolio.checkpoint()
assert decimal.DefaultContext.prec == 5
assert decimal.DefaultContext.traps[decimal.Inexact]
'''
        source = Path(sys.modules['fl2.host'].__file__).resolve().parents[1]
        subprocess.run([sys.executable, '-IB', '-c', script, str(source)], cwd=self.directory(), check=True, timeout=20)

    def test_writer_decimal_context(self):
        from decimal import Decimal, Inexact, ROUND_DOWN, localcontext

        def decide(asset, now, forecast, state, config):
            return {'A': dict(symbol='X', quantity=qty, expires_at=now+60)}, state

        installed = {'A': (1, decide)}
        for asset, cash, price, qty in [('stock', '10000', '100.01', 1), ('stock', '1000.71', '111.13', 9),
                                        ('perp', '10000', '9999.9', 1)]:
            row = {'X': dict(price=price, volume=qty, tradable=True)}
            with Host(self.directory(), asset, installed, cash=cash) as reference:
                self.assertTrue(reference.tick(60, row))
                pending = reference.portfolio.account.snapshot()
                self.assertTrue(reference.tick(120, row))
                filled = reference.portfolio.account.snapshot()
            for checkpoint in (False, True):
                root = self.directory()
                with self.subTest(asset=asset, cash=cash, checkpoint=checkpoint), localcontext(prec=5, rounding=ROUND_DOWN) as ctx:
                    ctx.traps[Inexact] = True
                    with Host(root, asset, installed, cash=cash) as h:
                        self.assertTrue(h.tick(60, row))
                        order, = h.portfolio.account.pending.values()
                        self.assertEqual(order['qty'], qty)
                        self.assertEqual(h.portfolio.account.snapshot(), pending)
                        self.assertTrue(h.tick(120, row))
                        self.assertEqual(h.portfolio.account.snapshot(), filled)
                        if checkpoint:
                            h.portfolio.checkpoint()
                    with Host(root, asset, installed, cash=cash) as h:
                        self.assertEqual(h.portfolio.account.available, Decimal(filled['available']))
                        self.assertEqual(h.portfolio.account.snapshot(), filled)
                        self.assertEqual(h.portfolio.account.positions['X'], {'A': qty})
                    self.assertEqual(ctx.prec, 5)
                    self.assertTrue(ctx.traps[Inexact])
                with Host(root, asset, installed, cash=cash) as h:
                    self.assertEqual(h.portfolio.account.snapshot(), filled)

    def finish(self, root):
        calls = []
        def observe(*args):
            calls.append(args[1])
            return strategy(*args)
        with Host(root,'stock',{'A':(1,observe),'B':(1,observe)}) as h:
            self.assertFalse(h.tick(60,ticks(5)))
            self.assertEqual(calls,[])
            self.assertTrue(h.tick(120,ticks(5)))
            self.assertFalse(h.tick(120,ticks(5)))
            self.assertTrue(h.tick(180,ticks(5)))
            self.assertEqual(calls,[120,120,180,180])
            p=h.portfolio
            self.assertEqual(p.account.positions, {'X':{'A':3,'B':2}})
            self.assertEqual(p.account.count,1)
            self.assertEqual(p.account.reserved,0)
            self.assertEqual(p.account.decision_time,180)
            return comparable(p)

    def test_process_exit(self):
        root=self.directory()
        with Host(root,'stock',INSTALLED) as h:
            for now in (60,120,180):
                h.tick(now,ticks(5))
            expected=comparable(h.portfolio)
            baseline_id = expected[0].pop('simulation_id')
        for point in ('decision','fill'):
            with self.subTest(point=point):
                root=self.directory()
                result=subprocess.run([sys.executable,'-IB',str(Path(__file__).resolve()),'--crash',point],
                                      cwd=root,timeout=20)
                self.assertEqual(result.returncode,37)
                actual = self.finish(root)
                self.assertNotEqual(actual[0].pop('simulation_id'), baseline_id)
                self.assertEqual(actual, expected)

    def test_binding_clock(self):
        for asset in ('stock', 'perp'):
            for mode in ('in_place', 'journal', 'checkpoint'):
                with self.subTest(asset=asset, mode=mode):
                    self.binding_clock(asset, mode)

    def binding_clock(self, asset, mode):
        calls = []
        def observe(asset, now, forecast, state, config):
            calls.append((now,config['instance'],config['version']))
            return {}, state
        root = self.directory()
        quote = ticks(1)
        if asset == 'perp':
            quote['X']['price'] = 100000
        owned = {'A':(1,observe), 'B':(1,observe)}
        host = Host(root,asset,owned)
        self.addCleanup(host.close)
        self.assertTrue(host.tick(60,quote))
        host.switch('A',2,observe,240,state={})
        owned['A'] = (2,observe)
        if mode != 'in_place':
            if mode == 'checkpoint':
                host.portfolio.checkpoint()
            host.close()
            host = Host(root,asset,owned)
            self.addCleanup(host.close)
        self.assertFalse(host.tick(120,quote))
        self.assertEqual(host.portfolio.account.decision_time,60)
        self.assertEqual(host.portfolio.venue.time,60)
        self.assertEqual(calls,[(60,'A',1),(60,'B',1)])
        with self.assertRaises(ValueError):
            host.switch('B',2,observe,239,state={})
        self.assertTrue(host.tick(240,quote))
        self.assertEqual(calls[-2:],[(240,'A',2),(240,'B',1)])
        host.switch('B',2,observe,240,state={})
        self.assertFalse(host.tick(240,quote))
        host.switch('A',3,observe,360,state={})
        self.assertFalse(host.tick(300,quote))
        self.assertEqual(host.portfolio.account.decision_time,240)
        self.assertTrue(host.tick(360,quote))
        self.assertEqual(calls[4:],[(360,'A',3),(360,'B',2)])

    def test_unconfirmed_switch(self):
        root = self.directory()
        with Host(root,'stock',INSTALLED) as h:
            p = h.portfolio
            send = p.venue.send
            def lost(*args):
                send(*args)
                raise ConnectionError('reply lost')
            p.venue.send = lost
            with self.assertRaises(ConnectionError):
                h.tick(60,ticks(5))
            self.assertEqual(p.account.pending['X-60']['status'],'UNKNOWN')
        with Host(root,'stock',INSTALLED) as h:
            p = h.portfolio
            p.venue.online = False
            with self.assertRaisesRegex(ValueError,'reconciliation'):
                h.switch('A',2,strategy,60,state={})
            p.venue.online = True
            with self.assertRaisesRegex(ValueError,'pending'):
                h.switch('A',2,strategy,60,state={})
            self.assertEqual(p.account.pending['X-60']['status'],'LIVE')
            self.assertEqual(p.account.state['A']['version'],1)
            self.assertEqual(p.account.count,1)

    def test_switch(self):
        root=self.directory()
        def upgraded(asset, now, forecast, state, config):
            return {}, dict(counter=state['counter']+1)
        updated={'A':(2,upgraded),'B':INSTALLED['B']}
        with Host(root,'stock',INSTALLED) as h:
            h.tick(60,ticks(5))
            with self.assertRaisesRegex(ValueError,'pending'):
                h.switch('A',2,upgraded,60,state={'counter':7})
            h.portfolio.venue.online=False
            self.assertFalse(h.tick(120,ticks(5)))
            with self.assertRaisesRegex(ValueError,'reconciliation'):
                h.switch('A',2,upgraded,120,state={'counter':7})
            h.portfolio.venue.online=True
            h.tick(120,ticks(5))
            h.portfolio.checkpoint()
            h.switch('A',2,upgraded,120,state={'counter':7})
        with self.assertRaisesRegex(ValueError,'bindings'):
            Host(root,'stock',INSTALLED)
        with Host(root,'stock',updated) as h:
            a=h.portfolio.account
            self.assertEqual(a.state['B'],dict(version=1,state={'slots':[60,120]}))
            self.assertEqual(a.positions,{'X':{'A':3,'B':2}})
            self.assertFalse(h.tick(120,ticks(5)))
            h.tick(180,ticks(5))
            self.assertEqual(a.state['A'],dict(version=2,state={'counter':8}))
            self.assertEqual(a.state['B']['state']['slots'],[60,120,180])
            self.assertEqual(a.count,1)


if __name__=='__main__':
    if sys.argv[1:2]==['--crash']:
        crash(sys.argv[2])
    else:
        unittest.main()
