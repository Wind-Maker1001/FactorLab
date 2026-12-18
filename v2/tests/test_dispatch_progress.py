import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from offline_dispatch import dispatch
from test_external_execution import session
from test_synthetic_orders import Host, setup


def sample(host, ticks, now, owners=None):
    async def until(deadline):
        pass

    result = asyncio.run(dispatch(
        {'perp': host}, start=now, slots=1, interval=15, due={'perp': [now]},
        instance_due=None if owners is None else {'perp': {now: owners}},
        quotes=lambda *_: ticks, clock=lambda: 0, until=until))
    event = result['events'][0]
    return event['markets']['perp'], event['dispatch']['perp'], event.get('report_gaps', [])


class DispatchProgress(TestCase):
    def test_partial_reentry_and_stop(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            strategies, ticks, wire, adapter, calls = setup(root, 'perp', 'ok')
            strategies['B'] = (1, lambda *args: ({'B': dict(symbol='Y', quantity=2, expires_at=120)}, {}))
            original = wire.send

            def send(req):
                original(req)
                return dict(wire.scope, kind='accept', oid=req['oid'], symbol=req['symbol'], remote=17, accepted_at=60)

            wire.send = send
            with Host(root, 'perp', strategies, adapter=adapter) as host:
                status, first, gaps = sample(host, ticks, 60)
                self.assertEqual((status, gaps), ('decided', []))
                self.assertEqual(first['progress'], 'partial')
                self.assertEqual(first['orders'], {'X-60': 'LIVE', 'Y-60': 'READY'})
                self.assertEqual(first['cursor'], first['tail'])
            with Host(root, 'perp', strategies, adapter=adapter) as host:
                self.assertEqual(sample(host, ticks, 60), ('already_committed', first, []))
                status, later, gaps = sample(host, ticks, 75)
                self.assertEqual((status, gaps, later['committed']), ('no_decision', [], False))
                self.assertNotIn('orders', later)
                self.assertEqual(later['obligations'], first['obligations'])
                self.assertEqual(calls, [('A', 60)])
                self.assertEqual(wire.accepted, {'X-60'})

    def test_unsent_and_control(self):
        with TemporaryDirectory() as tmp:
            host, ticks, wire = session(Path(tmp), 'perp')
            wire.admission_snapshot = lambda req: None
            with host:
                status, detail, _ = sample(host, ticks, 60)
                self.assertEqual((status, detail['progress']), ('decided', 'unsent'))
                host.portfolio.stop(60)
                status, detail, _ = sample(host, ticks, 60)
                self.assertEqual((status, detail['control']), ('already_committed', 'STOPPED'))
                self.assertEqual(detail['orders'], {'X-60': 'UNSENT'})
                self.assertEqual(sample(host, ticks, 75)[0], 'stopped')
                host.portfolio.halt(76)
                self.assertEqual(sample(host, ticks, 90)[0], 'halted')
                self.assertFalse(wire.accepted)

    def test_old_live_and_empty_decision(self):
        with TemporaryDirectory() as tmp:
            host, ticks, wire = session(Path(tmp), 'perp')
            with host:
                self.assertEqual(sample(host, ticks, 60)[1]['progress'], 'accepted')
                status, detail, _ = sample(host, ticks, 75, set())
                self.assertEqual((status, detail['progress'], detail['orders']), ('decided', 'no_orders', {}))
                self.assertIn('X-60', host.portfolio.account.pending)
                wire.add(wire.end, wire.fill)
                wire.history = []
                status, detail, gaps = sample(host, ticks, 90)
                self.assertEqual((status, gaps, detail['committed']), ('report_gap', ['perp'], False))
                self.assertLess(detail['cursor'], detail['tail'])
                self.assertEqual(detail['obligations']['pending']['X-60']['status'], 'LIVE')

    def test_unknown_is_not_acceptance(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            strategies, ticks, wire, adapter, _ = setup(root, 'perp', 'lost')
            with Host(root, 'perp', strategies, adapter=adapter) as host:
                status, detail, _ = sample(host, ticks, 60)
                self.assertEqual((status, detail['progress']), ('unknown', 'unconfirmed'))
                self.assertEqual(detail['orders'], {'X-60': 'UNKNOWN'})
                self.assertNotIn('orders', sample(host, ticks, 75)[1])

    def test_old_recovery_and_new_order_same_slot(self):
        for confirmed in (False, True):
            with self.subTest(confirmed=confirmed), TemporaryDirectory() as tmp:
                host, ticks, wire = session(Path(tmp), 'perp')
                with host:
                    adapter = host.portfolio._adapter
                    with patch.object(adapter, 'attempt', side_effect=InterruptedError), self.assertRaises(InterruptedError):
                        host.tick(60, ticks)
                    self.assertEqual(host.portfolio.account.pending['X-60']['status'], 'READY')
                    wire.ack['accepted_at'] = 75
                    original = wire.send
                    attempts = []

                    def send(req):
                        attempts.append(req['oid'])
                        if req['oid'] == 'X-60':
                            return original(req)
                        if not confirmed:
                            raise TimeoutError
                        return dict(wire.scope, kind='accept', oid=req['oid'], symbol='Y', remote=18, accepted_at=75)

                    wire.send = send
                    status, detail, gaps = sample(host, ticks, 75, {'B'})
                    self.assertEqual(attempts, ['X-60', 'Y-75'])
                    self.assertEqual(gaps, [])
                    self.assertEqual(host.portfolio.account.pending['X-60']['status'], 'LIVE')
                    self.assertEqual(detail['orders'], {'Y-75': 'LIVE' if confirmed else 'UNKNOWN'})
                    self.assertEqual(detail['progress'], 'accepted' if confirmed else 'unconfirmed')
                    self.assertEqual(status, 'decided' if confirmed else 'unknown')
                    self.assertEqual(sample(host, ticks, 75)[1], detail)
                    self.assertEqual(attempts, ['X-60', 'Y-75'])

    def test_reopened_unknown_then_late_acceptance(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            strategies, ticks, wire, adapter, _ = setup(root, 'perp', 'lost')
            with Host(root, 'perp', strategies, adapter=adapter) as host:
                initial = sample(host, ticks, 60)[1]
            for stamp in (75, 90):
                host, ticks, wire = session(root, 'perp')
                if stamp == 90:
                    wire.add(wire.ack)
                with host, patch.object(wire, 'send', side_effect=AssertionError):
                    _, detail, gaps = sample(host, ticks, stamp)
                    self.assertFalse(gaps)
                    self.assertNotIn('orders', detail)
                    held = detail['obligations']
                    self.assertEqual(held['reserved'], '66.78')
                    self.assertEqual(held['pending']['X-60']['status'], 'UNKNOWN' if stamp == 75 else 'LIVE')
            self.assertEqual(initial['obligations']['pending']['X-60']['status'], 'UNKNOWN')

    def test_late_fill_releases_only_after_receipt(self):
        with TemporaryDirectory() as tmp:
            host, ticks, wire = session(Path(tmp), 'perp')
            with host:
                sample(host, ticks, 60)
                wire.add(wire.end)
                _, detail, _ = sample(host, ticks, 75, set())
                item = detail['obligations']['pending']['X-60']
                self.assertEqual(item['status'], 'AWAITING_FILLS')
                self.assertEqual(item['missing_fills'], 2)
                self.assertEqual(item['reserved'], '66.78')
                for fill in wire.history:
                    wire.add(dict(fill, settle_at=None))
                _, after, _ = sample(host, ticks, 90, set())
                self.assertEqual(after['obligations'], dict(reserved='0', pending={}))

    def test_cancel_in_flight(self):
        with TemporaryDirectory() as tmp:
            host, ticks, wire = session(Path(tmp), 'perp')
            with host:
                sample(host, ticks, 60)
                requests = []
                wire.cancel = requests.append
                host.portfolio.cancel('X-60', 64)
                _, detail, _ = sample(host, ticks, 75, set())
                item = detail['obligations']['pending']['X-60']
                self.assertTrue(item['canceling'])
                self.assertEqual(item['reserved'], '66.78')
                self.assertEqual(len(requests), 1)
