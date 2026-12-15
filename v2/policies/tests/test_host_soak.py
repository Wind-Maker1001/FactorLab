import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fl2.host import Host
import sys

sys.path.insert(0, str(Path(__file__).parents[2] / 'tools'))
try:
    from host_soak import run
    from soak_summary import summarize
finally:
    sys.path.pop(0)


class Observation(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/'run'
        self.now = 0.

    def simulate(self, *, restart=False, jump=False):
        async def until(deadline):
            self.now = max(self.now, deadline)
            if jump and deadline == 1:
                self.now += 2
        return asyncio.run(run(self.root,8,interval=1,recover_every=3,clock=lambda:self.now,
                               until=until,restart=restart))

    def test_independent_due(self):
        r = self.simulate(jump=True)
        self.assertEqual(r,summarize(self.root))
        self.assertEqual((r['executed'],r['missed']),(6,2))
        stock,perp = r['markets']['stock'],r['markets']['perp']
        self.assertEqual((stock['scheduled'],stock['actual'],stock['missed'],stock['paused']),(4,3,1,1))
        self.assertEqual((perp['scheduled'],perp['actual'],perp['missed'],perp['paused']),(8,6,2,3))
        self.assertEqual(r['recoveries'],2)
        self.assertTrue(r['recovery_consistent'])

    def test_restart_between_markets(self):
        original = Host.tick
        def stop(host, now, ticks):
            result = original(host, now, ticks)
            if host.portfolio.account.asset == 'stock' and host.portfolio.account.state['B']['state']['step']==2:
                raise InterruptedError('after stock commit')
            return result
        with patch.object(Host,'tick',stop), self.assertRaises(InterruptedError):
            self.simulate()
        fragment = summarize(self.root)
        self.assertEqual((fragment['status'],fragment['unobserved']),('fragment',6))
        r = self.simulate(restart=True)
        self.assertEqual(r,summarize(self.root))
        self.assertEqual(len(r['segments']),2)
        self.assertEqual(r['timed_samples'],7)
        self.assertEqual(r['markets']['stock']['already_committed'],1)
        last = {}
        for line in (self.root/'samples.jsonl').read_text().splitlines():
            row = json.loads(line)
            if row['kind']=='sample':
                last.update(row['markets'])
        self.assertEqual(last['stock']['steps'],dict(A=2,B=4))
        self.assertEqual(last['perp']['steps'],dict(A=4,B=8))
        with self.assertRaises(ValueError):
            self.simulate(restart=True)

    def test_late_restart_and_tail(self):
        original = Host.tick
        for jump in (1, 6):
            root = self.root.parent/str(jump)
            def drive(restart, delay=0, interrupt=False):
                now = [0]
                async def until(deadline):
                    if interrupt:
                        raise InterruptedError('after restart evidence')
                    now[0] = max(delay,deadline)
                return asyncio.run(run(root,8,interval=1,recover_every=3,restart=restart,
                                       clock=lambda:now[0],until=until))
            def stop(host, stamp, ticks):
                result = original(host,stamp,ticks)
                if result and host.portfolio.account.asset == 'stock' and host.portfolio.account.state['B']['state']['step']==2:
                    raise InterruptedError('stock durable, perpetual not yet dispatched')
                return result
            with patch.object(Host,'tick',stop), self.assertRaises(InterruptedError):
                drive(False)
            with self.assertRaises(InterruptedError):
                drive(True,interrupt=True)
            partial = summarize(root)
            self.assertEqual(partial['markets']['stock']['actual'],2)
            self.assertEqual(partial['markets']['stock']['unobserved'],2)
            result = drive(True,jump)
            self.assertEqual(result,summarize(root))
            stock, perp = result['markets']['stock'],result['markets']['perp']
            self.assertEqual(stock['already_committed'],1)
            self.assertEqual(stock['paused'],2 if jump==1 else 1)
            self.assertEqual((stock['actual'],stock['missed']),(4,0) if jump==1 else (2,2))
            self.assertEqual((perp['actual'],perp['missed']),(7,1) if jump==1 else (2,6))
            self.assertEqual(result['timed_samples'],8-jump)

    def test_v1_distinct(self):
        self.root.mkdir()
        env = dict(workload=1,slots=2,interval=60,recover_every=3,synthetic_start=0,synthetic_step=60)
        (self.root/'environment.json').write_text(json.dumps(env))
        sample = dict(kind='sample',index=0,time=0,missed=0,seconds=.25,lateness=.5,
                      markets=dict(stock=dict(fills=1),perp=dict(fills=2)))
        (self.root/'samples.jsonl').write_text(json.dumps(sample)+'\n')
        old = summarize(self.root)
        self.assertEqual(old['fills'],dict(stock=1,perp=2))
        self.assertEqual(old['scheduled_to_completion_p99_seconds'],.75)
        with self.assertRaises(ValueError):
            self.simulate(restart=True)
