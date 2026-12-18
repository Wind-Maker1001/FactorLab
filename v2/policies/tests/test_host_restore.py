import json
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
import host_soak as soak
from offline_dispatch import dispatch
from simulation_backup import backup_dual, backup_observation, restore_dual


class HostRestore(IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.calls = []
        strategy = soak.strategy

        def tracked(asset, now, forecast, state, config):
            self.calls.append((asset, (now-soak.EPOCH)//60, config['instance']))
            return strategy(asset, now, forecast, state, config)

        self.enterContext(patch.object(soak, 'strategy', tracked))

    async def observe(self, path, *, restart=False, stop=None, stride=1, backup=None, elapsed=0):
        clock = [0.0]
        self.calls.clear()

        async def until(deadline):
            clock[0] = max(clock[0], deadline)

        async def interrupted(*args, **kwargs):
            observe = kwargs['observe']

            def sample(event, before):
                observe(event, before)
                if (event['time']-soak.EPOCH)//60 == stop:
                    raise InterruptedError

            kwargs['observe'] = sample
            return await dispatch(*args, **kwargs)

        with patch.object(soak, 'dispatch', interrupted), patch.object(soak.time, 'time', return_value=1000+elapsed):
            return await soak.run(path, 5, interval=1, stock_every=stride, pause_at=2, resume_at=4,
                                  restart=restart, backup=backup, origin_utc=1000 if backup else None,
                                  clock=lambda: clock[0], until=until)

    async def test_pause_across_version_rollback(self):
        from fl2.host import retirement_preview, status

        root = self.root / 'switch'
        with self.assertRaises(InterruptedError):
            await self.observe(root, stop=2)
        now = soak.EPOCH + 121
        installed = {k: (1, soak.strategy) for k in 'AB'}
        for asset in soak.ASSETS:
            def read(version, *, schedule):
                cut = status(root, asset)
                expected = dict(version=version, paused=True)
                if schedule is not None:
                    expected['pause_schedule'] = schedule
                self.assertEqual(cut['instances']['A'], expected)
                plan = retirement_preview(root, asset, cut['simulation_id'], soak.EPOCH, ids)
                self.assertEqual(plan['seq'], cut['seq'])
                self.assertFalse(plan['ready'])
                self.assertEqual(status(root, asset), cut)
                return plan['children']

            with soak.Host(root, asset, installed) as h:
                p = h.portfolio
                first, = p.db.execute("SELECT body FROM events WHERE json_extract(body,'$.kind')='decision' ORDER BY seq LIMIT 1").fetchone()
                ids = list(json.loads(first)['orders'])
                saved = p.account.state['A']['state']
                with self.assertRaisesRegex(ValueError, 'resume before switching'):
                    h.switch('A', 2, soak.strategy, now, state={})
                original = read(1, schedule=['host_soak', soak.EPOCH + 120, soak.EPOCH + 240])
                h.resume('A', now)
                h.switch('A', 2, soak.strategy, now, state={})
                h.pause('A', now)
                p.checkpoint()
            with soak.Host(root, asset, dict(installed, A=(2, soak.strategy))) as h:
                with self.assertRaisesRegex(ValueError, 'resume before switching'):
                    h.switch('A', 1, soak.strategy, now, state=saved)
                self.assertEqual(read(2, schedule=None), original)
                h.resume('A', now)
                h.switch('A', 1, soak.strategy, now, state=saved)
                h.pause('A', now)
                self.assertEqual(read(1, schedule=None), original)
        await self.observe(root, restart=True, elapsed=4)
        for asset in soak.ASSETS:
            self.assertNotIn((asset, 4, 'A'), self.calls)
            self.assertIn((asset, 4, 'B'), self.calls)
            self.assertEqual(status(root, asset)['instances']['A'], dict(version=1, paused=True))

    async def test_repeated_backup_keeps_initial_clock(self):
        source, middle, final = (self.root / n for n in ('source', 'middle', 'final'))
        with self.assertRaises(InterruptedError):
            await self.observe(source, stop=0, stride=2)
        with self.assertRaises(InterruptedError):
            await self.observe(source, restart=True, stop=1, stride=2, elapsed=1)
        self.assertEqual(self.calls, [('perp', 1, 'A'), ('perp', 1, 'B')])
        first, second = self.root/'first', self.root/'second'
        backup_observation(source, first)
        with self.assertRaises(InterruptedError):
            await self.observe(middle, backup=first, stop=2, stride=2, elapsed=2)
        backup_observation(middle, second)
        for snap in (first, second):
            self.assertEqual(json.loads((snap/'manifest.json').read_text())['schedule']['origin_utc'], 1000)
        result = await self.observe(final, backup=second, stride=2, elapsed=4)
        self.assertEqual(result['environment']['origin_utc'], 1000)
        self.assertEqual((result['excluded_before_slot'], result['scheduled'], result['missed'], result['timed_samples']), (3, 2, 1, 1))
        self.assertEqual([s['utc'] for s in result['segments']], [1004])
        self.assertEqual(self.decisions(final, 'stock'), [0, 2, 4])
        self.assertEqual(self.decisions(final, 'perp'), [0, 1, 2, 4])
        self.assertEqual(len(self.calls), 4)
        self.assertTrue(all(t == 4 for _, t, _ in self.calls))

    def decisions(self, path, asset):
        with closing(sqlite3.connect(path / f'{asset}-pool.sqlite')) as db:
            rows = db.execute("SELECT body FROM events WHERE json_extract(body,'$.kind')='decision' ORDER BY seq")
            return [(json.loads(body)['time']-soak.EPOCH)//60 for body, in rows]

    async def test_observation_and_business_cursors(self):
        source = self.root / 'source'
        for index in (0, 2):
            with self.assertRaises(InterruptedError):
                await self.observe(source, restart=index != 0, stop=index)
            backup_dual(source, self.root / f'cut{index}')
            shutil.copyfile(source / 'samples.jsonl', self.root / f'log{index}')
        expected = {a: dict(cash='10000', instances={k: dict(version=1, inputs={}) for k in 'AB'})
                    for a in soak.ASSETS}
        for case, cut, log in [('missing', 0, None), ('metadata_only', 0, None), ('ahead', 0, 2),
                               ('behind', 2, 0), ('aligned', 0, 0)]:
            with self.subTest(case=case):
                path = self.root / case
                restore_dual(self.root / f'cut{cut}', path, expected)
                if case != 'missing':
                    shutil.copyfile(source / 'environment.json', path / 'environment.json')
                if log is None:
                    with self.assertRaises(FileNotFoundError):
                        await self.observe(path, restart=True)
                    self.assertFalse(self.calls)
                    continue
                samples = path / 'samples.jsonl'
                shutil.copyfile(self.root / f'log{log}', samples)
                if case == 'ahead':
                    before = samples.read_bytes()
                    with self.assertRaisesRegex(ValueError, 'ahead of durable'):
                        await self.observe(path, restart=True)
                    self.assertFalse(self.calls)
                    self.assertEqual(before, samples.read_bytes())
                    for asset in soak.ASSETS:
                        self.assertEqual(self.decisions(path, asset), [0])
                    continue
                result = await self.observe(path, restart=True)
                self.assertEqual(result['executed'], 4 if case == 'behind' else 5)
                self.assertTrue(all(t > cut for _, t, _ in self.calls))
                for asset in soak.ASSETS:
                    self.assertEqual(self.decisions(path, asset), list(range(5)))

    async def test_local_gap_and_verification_only_restart(self):
        from fl2.exchange import Exchange
        from fl2.portfolio import Portfolio
        from soak_summary import summarize
        send = Exchange.send
        reconcile = Portfolio.reconcile

        def lost(venue, *args):
            send(venue, *args)
            raise TimeoutError

        def interrupted(portfolio, now):
            if portfolio.account.control == 'HALTED':
                raise InterruptedError
            return reconcile(portfolio, now)

        async def stopped(hosts, **kwargs):
            observe = kwargs['observe']

            def sample(event, before):
                if event['time'] == soak.EPOCH:
                    hosts['stock'].portfolio.stop(event['time'])
                    hosts['perp'].portfolio.halt(event['time'])
                observe(event, before)

            return await dispatch(hosts, **dict(kwargs, observe=sample))

        clock = [0]

        async def until(deadline):
            clock[0] = deadline

        root = self.root / 'split'
        with patch.object(Exchange, 'send', lost), patch.object(Portfolio, 'reconcile', interrupted), \
                patch.object(soak, 'dispatch', stopped):
            with self.assertRaises(InterruptedError):
                await soak.run(root, 2, interval=1, stock_every=1, clock=lambda: clock[0], until=until)
        fragment = summarize(root)
        self.assertEqual(fragment['status'], 'fragment')
        self.assertIsNone(fragment['recovery_consistent'])
        self.assertCountEqual(fragment['pending_report_gaps'], soak.ASSETS)
        with patch.object(soak.time, 'time', return_value=1900000000.25):
            result = await soak.run(root, 2, interval=1, stock_every=1, restart=True)
        self.assertTrue(result['recovery_consistent'])
        self.assertFalse(result.get('pending_report_gaps'))
        for market in result['markets'].values():
            self.assertEqual(market['report_gaps'], 2)
            last = market['last_obligations']
            self.assertIsNone(last['time'])
            self.assertEqual(last['observed_utc'], 1900000000.25)
            self.assertEqual(last['cursor'], last['tail'])
            self.assertEqual(last['pending'][f'X-{soak.EPOCH}']['status'], 'LIVE')
        (root / 'summary.json').unlink()
        log = root / 'samples.jsonl'
        rows = [json.loads(line) for line in log.read_text().splitlines()]
        del rows[-1]['observed_utc']
        log.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        for market in summarize(root)['markets'].values():
            self.assertNotIn('observed_utc', market['last_obligations'])

    async def test_local_unknown_at_final_recovery(self):
        from fl2.exchange import Exchange
        from soak_summary import summarize

        async def interrupted(hosts, **kwargs):
            observe = kwargs['observe']

            def sample(event, before):
                hosts['stock'].portfolio.stop(event['time'])
                observe(event, before)

            return await dispatch(hosts, **dict(kwargs, observe=sample))

        async def until(deadline):
            pass

        root = self.root / 'unknown'
        with patch.object(soak, 'dispatch', interrupted), patch.object(Exchange, 'send', side_effect=TimeoutError):
            result = await soak.run(root, 1, clock=lambda: 0, until=until)
        self.assertTrue(result['recovery_consistent'])
        self.assertEqual(result, summarize(root))
        oid = f'X-{soak.EPOCH}'
        sample = next(json.loads(line) for line in (root / 'samples.jsonl').read_text().splitlines()
                      if json.loads(line)['kind'] == 'sample')
        for asset, market in result['markets'].items():
            self.assertEqual(market['unknown_committed'], 1)
            self.assertEqual(sample['markets'][asset]['account']['obligations']['pending'][oid]['status'], 'UNKNOWN')
            last = market['last_obligations']
            self.assertEqual((last['status'], last['time']), ('recovery', soak.EPOCH))
            self.assertEqual(last['cursor'], last['tail'])
            if asset == 'stock':
                self.assertEqual((last['control'], last['pending'][oid]['status'], last['reserved']),
                                 ('STOPPED', 'UNKNOWN', '300.15'))
            else:
                self.assertEqual((last['control'], last['pending'], last['reserved']), ('RUNNING', {}, '0'))

    async def test_only_release_own_pause(self):
        installed = {k: (1, soak.strategy) for k in 'AB'}
        for mode in ('scheduled', 'manual', 'legacy'):
            with self.subTest(mode=mode):
                source, snap, target = (self.root / (mode + n) for n in ('src', 'snap', 'out'))
                with self.assertRaises(InterruptedError):
                    await self.observe(source, stop=2)
                with soak.Host(source, 'stock', installed) as h:
                    p = h.portfolio
                    self.assertTrue(p.account.state['A']['paused'])
                    if mode == 'manual':
                        h.pause('A', soak.EPOCH + 121)
                    elif mode == 'legacy':
                        p.account.state['A'].pop('pause_schedule')
                    p.checkpoint()
                from fl2.operations import invoke
                for asset in soak.ASSETS:
                    cut = invoke(dict(op='host.status', version=1, args=dict(output=str(source), asset=asset)))['result']
                    expected = dict(version=1, paused=True)
                    if asset == 'perp' or mode == 'scheduled':
                        expected['pause_schedule'] = ['host_soak', soak.EPOCH + 120, soak.EPOCH + 240]
                    self.assertEqual(cut['instances']['A'], expected)
                    self.assertNotIn('pause_schedule', cut['instances']['B'])
                with self.assertRaises(InterruptedError):
                    await self.observe(source, restart=True, stop=3, elapsed=3)
                self.assertNotIn(('stock', 3, 'A'), self.calls)
                backup_observation(source, snap)
                for path, options in [(source, dict(restart=True)), (target, dict(backup=snap))]:
                    await self.observe(path, elapsed=4, **options)
                    self.assertEqual(('stock', 4, 'A') in self.calls, mode == 'scheduled')
                    self.assertIn(('perp', 4, 'A'), self.calls)
                    self.assertIn(('stock', 4, 'B'), self.calls)
                    with soak.Host(path, 'stock', installed) as h:
                        binding = h.portfolio.account.state['A']
                        self.assertEqual(binding.get('paused', False), mode != 'scheduled')
                        self.assertNotIn('pause_schedule', binding)

    async def test_skewed_halt_and_paused_sibling(self):
        installed = {k: (1, soak.strategy) for k in 'AB'}
        for control in ('stop', 'halt'):
            with self.subTest(control=control):
                source, snap, target = (self.root / (control + n) for n in ('src', 'snap', 'out'))
                with self.assertRaises(InterruptedError):
                    await self.observe(source, stop=0)
                with soak.Host(source, 'stock', installed) as h:
                    p = h.portfolio
                    h.pause('A', soak.EPOCH + 1)
                    p.venue.trade(soak.EPOCH + 60, {'X': dict(price=100, volume=3, tradable=True)})
                    getattr(p, control)(soak.EPOCH + 60)
                with soak.Host(source, 'perp', installed) as h:
                    h.pause('A', soak.EPOCH + 1)
                points = backup_observation(source, snap)
                self.assertGreater(points['stock']['clock'], points['perp']['clock'])
                self.assertLess(points['stock']['cursor'], points['stock']['tail'])
                with self.assertRaises(InterruptedError):
                    await self.observe(target, backup=snap, elapsed=1, stop=1)
                self.assertEqual(self.calls, [('perp', 1, 'B')])
                sample = json.loads((target / 'samples.jsonl').read_text().splitlines()[-1])
                stock, perp = (sample['markets'][a] for a in ('stock', 'perp'))
                self.assertEqual(stock['status'], 'halted' if control == 'halt' else 'stopped')
                self.assertEqual(stock['steps'], {'A': 1, 'B': 1})
                self.assertEqual(perp['steps'], {'A': 1, 'B': 2})
                self.assertTrue(stock['paused'] and perp['paused'])
                with soak.Host(target, 'stock', installed) as h:
                    p = h.portfolio
                    self.assertEqual(p.account.control, 'HALTED' if control == 'halt' else 'STOPPED')
                    self.assertTrue(p.account.state['A']['paused'])
                    self.assertEqual(p.account.decision_time, soak.EPOCH)
                    self.assertEqual(p.account.remote_cursor, points['stock']['cursor'])
                    self.assertTrue(p.reconcile(soak.EPOCH + 60))
                    self.assertEqual(p.account.positions['X'], {'A': 2, 'B': 1})
                    self.assertEqual(p.account.reserved, 0)
                    self.assertEqual(p.account.count, 1)
                with soak.Host(target, 'perp', installed) as h:
                    self.assertTrue(h.portfolio.account.state['A']['paused'])
                    self.assertEqual(h.portfolio.account.positions['X'], {'A': 2, 'B': 1})
                    self.assertEqual(h.portfolio.account.count, 1)

    async def test_partial_commit_and_expiry(self):
        source = self.root / 'partial'
        tick = soak.Host.tick

        def interrupt(host, now, *args, **kwargs):
            if host.portfolio.account.asset == 'perp' and now == soak.EPOCH + 120:
                raise InterruptedError
            return tick(host, now, *args, **kwargs)

        with patch.object(soak.Host, 'tick', interrupt), self.assertRaises(InterruptedError):
            await self.observe(source, stride=2)
        snap = self.root / 'backup'
        backup_dual(source, self.root / 'ordinary')
        with self.assertRaisesRegex(ValueError, 'observation snapshot required'):
            await self.observe(self.root / 'reject', stride=2, backup=self.root / 'ordinary')
        self.assertFalse((self.root / 'reject').exists())
        backup_observation(source, snap)
        with self.assertRaisesRegex(ValueError, 'schedule mismatch'):
            await self.observe(self.root / 'reject', stride=1, backup=snap)
        self.assertFalse((self.root / 'reject').exists())
        await self.observe(source, restart=True, stride=2)
        self.assertEqual([c for c in self.calls if c[1] == 2], [('perp', 2, 'B')])
        for elapsed, executed, timed in [(2, 3, 2), (3, 2, 2), (6, 0, 0)]:
            path = self.root / str(elapsed)
            result = await self.observe(path, stride=2, backup=snap, elapsed=elapsed)
            self.assertEqual((result['scheduled'], result['executed'], result['timed_samples']), (3, executed, timed))
            self.assertEqual([c for c in self.calls if c[1] == 2], [('perp', 2, 'B')] if elapsed == 2 else [])
            self.assertTrue(all(t >= elapsed for _, t, _ in self.calls))
            self.assertEqual(result, soak.summarize(path))
