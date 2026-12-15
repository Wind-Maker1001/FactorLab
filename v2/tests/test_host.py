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
