import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from runpy import run_path

summary = run_path(str(Path(__file__).parents[2] / 'tools' / 'soak_summary.py'))
summarize, _host_summary = summary['summarize'], summary['_host_summary']


class ControlSummary(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = dict(workload=2, slots=8, stride=dict(stock=2, perp=1), synthetic_start=100,
                        synthetic_step=60, interval=1, recover_every=100)
        (self.root/'environment.json').write_text(json.dumps(self.env))
        self.last = -1
        self.emit(kind='start', offset=0)

    def emit(self, **row):
        with (self.root/'samples.jsonl').open('a') as stream:
            print(json.dumps(row),file=stream)

    def sample(self, i, perp, stock=None):
        stamp = 100+60*i
        markets = {}
        for asset, status in [('stock',stock),('perp',perp)]:
            if status:
                committed = status in ('decided','already_committed','unknown_committed')
                markets[asset] = dict(status='unknown' if status=='unknown_committed' else status,
                                      decision_time=stamp if committed else -1,paused=True)
        self.emit(kind='sample', index=i, time=stamp, missed=i-self.last-1, markets=markets,
                  seconds=.2, lateness=.1)
        self.last = i

    def test_dispatch_evidence(self):
        self.sample(0, 'decided', 'stopped')
        for index, status, progress in [(1, 'decided', 'partial'), (2, 'unknown', 'unconfirmed'),
                                        (3, 'decided', 'no_orders'), (4, 'decided', 'unsent')]:
            stamp = 100 + 60*index
            detail = dict(committed=True, progress=progress, cursor=3, tail=3)
            markets = dict(perp=dict(status=status, decision_time=stamp, paused=False, dispatch=detail))
            if not index % 2:
                markets['stock'] = dict(status='stopped', decision_time=-1, paused=False)
            self.emit(kind='sample', index=index, time=stamp, missed=0, markets=markets, seconds=.2, lateness=.1)
        self.last = 4
        self.sample(5, 'no_decision')
        self.emit(kind='recovery', count=6, consistent=dict(stock=True, perp=True))
        report = _host_summary(self.root, self.env, True)
        m = report['markets']['perp']
        self.assertEqual((m['actual'], m['unknown_committed'], m['missed']), (5, 1, 3))
        self.assertEqual(m['dispatch'], dict(partial=1, unconfirmed=1, no_orders=1, unsent=1))
        self.assertEqual(m['missed_by_reason'], dict(no_decision=1, schedule_skipped=2))
        (self.root/'summary.json').write_text(json.dumps(report))
        self.assertEqual(summarize(self.root), report)

    def test_cross_slot_obligations_and_old_samples(self):
        self.sample(0, 'unknown_committed', 'stopped')
        held = dict(reserved='66.78', pending={'X-60': dict(status='UNKNOWN', reserved='66.78', canceling=False)})
        detail = dict(committed=False, obligations=held, cursor=4, tail=4)
        self.emit(kind='sample', index=1, time=160, missed=0, seconds=.2, lateness=.1,
                  markets=dict(perp=dict(status='no_decision', decision_time=100, paused=True, dispatch=detail)))
        self.last = 1
        report = _host_summary(self.root, self.env, False)
        market = report['markets']['perp']
        self.assertEqual(market['actual'], 1)
        self.assertEqual(market['last_obligations'], dict(held, time=160, cursor=4, tail=4))
        self.sample(2, 'decided', 'stopped')
        self.assertNotIn('last_obligations', _host_summary(self.root, self.env, False)['markets']['perp'])

    def test_reasons(self):
        self.sample(0,'unknown_committed','stopped')
        self.sample(1,'unknown')
        self.sample(2,'feed_disconnected','halted')
        self.sample(4,'disconnected','unknown_committed')
        self.sample(5,'no_decision')
        self.emit(kind='recovery',count=5,consistent=dict(stock=True,perp=True))
        path = self.root/'summary.json'
        report = _host_summary(self.root, self.env, True)
        self.assertEqual(report['missed'],3)
        a,b = report['markets'].values()
        self.assertEqual((a['actual'],a['stopped'],a['halted'],a['missed']),(1,1,1,1))
        self.assertEqual(a['missed_by_reason'],{'schedule_skipped':1})
        self.assertEqual((b['actual'],b['paused'],b['unknown_committed'],b['missed']),(1,1,1,7))
        self.assertEqual(b['missed_by_reason'],dict(schedule_skipped=3,feed_disconnected=1,
                                                    disconnected=1,no_decision=1,unknown=1))
        path.write_text(json.dumps(report))
        self.assertEqual(summarize(self.root), report)

    def test_controls_reject_legacy_misses(self):
        for status in ('stopped', 'halted'):
            with self.subTest(status=status):
                (self.root/'samples.jsonl').write_text('')
                self.last = -1
                self.emit(kind='start', offset=0)
                self.sample(0, status, 'decided')
                self.emit(kind='recovery',count=1,consistent=dict(stock=True,perp=True))
                old = _host_summary(self.root, self.env, True)
                old['markets']['perp'] = dict(scheduled=8, actual=0, already_committed=0,
                                             paused=0, missed=8, unobserved=0)
                (self.root/'summary.json').write_text(json.dumps(old))
                with self.assertRaises(ValueError):
                    summarize(self.root)

    def test_legacy_completion(self):
        self.sample(0,'unknown_committed','disconnected')
        self.sample(1,'unknown')
        self.emit(kind='recovery',count=2,consistent=dict(stock=True,perp=True))
        path = self.root/'summary.json'
        old = _host_summary(self.root,self.env,True,legacy=True)
        self.assertEqual(old['markets']['perp']['missed'],8)
        path.write_text(json.dumps(old))
        report = summarize(self.root)
        self.assertEqual(report['markets']['perp']['unknown_committed'],1)
        self.assertEqual(report['markets']['stock']['missed_by_reason']['disconnected'],1)
        old['markets']['stock']['missed'] -= 1
        path.write_text(json.dumps(old))
        with self.assertRaises(ValueError):
            summarize(self.root)

    def test_repeated_restart_gap(self):
        self.sample(0,'stopped','decided')
        for _ in range(2):
            self.emit(kind='start',offset=1,committed=dict(stock=dict(time=220,paused=False)))
        a,b = summarize(self.root)['markets'].values()
        self.assertEqual((a['actual'],a['unobserved'],a['missed']),(2,2,0))
        self.assertEqual((b['stopped'],b['unobserved'],b['missed']),(1,7,0))
        self.sample(3,'halted')
        a,b = summarize(self.root)['markets'].values()
        self.assertEqual((a['actual'],a['already_committed'],a['missed']),(2,1,0))
        self.assertEqual((b['missed_by_reason'],b['unobserved']),({'schedule_skipped':2},4))

    def test_recovered_unknown(self):
        self.emit(kind='start',offset=0,committed=dict(stock=dict(time=100,paused=True)))
        self.sample(0,'disconnected','unknown_committed')
        r = summarize(self.root)
        a = r['markets']['stock']
        self.assertEqual(a['unknown_committed'],1)
        self.assertEqual((a['actual'],a['already_committed'],a['paused'],a['missed'],r['timed_samples']),(1,1,1,0,0))

    def test_ordinary_shape(self):
        self.sample(0,'decided','decided')
        self.sample(3,'decided')
        self.assertEqual(summarize(self.root)['markets']['stock'],dict(scheduled=4,actual=1,
                         already_committed=0,paused=1,missed=1,unobserved=2))
