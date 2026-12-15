from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.host import Host


class AccountControl(TestCase):
    def test_control(self):
        for asset in ('stock', 'perp'):
            for status in ('READY', 'UNKNOWN', 'LIVE'):
                for checkpoint in (False, True):
                    with self.subTest(asset=asset, status=status, checkpoint=checkpoint), TemporaryDirectory() as root:
                        self.exercise(root, asset, status, checkpoint)

    def exercise(self, root, asset, status, checkpoint):
        calls = []
        def decide(asset, now, forecast, state, config):
            owner = config['instance']
            calls.append((owner, now))
            return {owner: dict(symbol='X', quantity=2, expires_at=now+60)}, state

        ticks = {'X': dict(price=100 if asset == 'stock' else 100000, volume=10, tradable=True)}
        args = root, asset, {k: (1, decide) for k in ('A','B')}
        with Host(*args) as h:
            p = h.portfolio
            if status == 'LIVE':
                h.tick(60, ticks)
            else:
                append = p.append
                send = p.venue.send
                def interrupted(event):
                    append(event)
                    if event['kind'] == 'decision':
                        raise InterruptedError
                def lost(*args):
                    send(*args)
                    raise InterruptedError
                fault = patch.object(p, 'append', interrupted) if status == 'READY' else patch.object(p.venue, 'send', lost)
                with fault, self.assertRaises(InterruptedError):
                    h.tick(60, ticks)
            reserve = p.account.reserved
            self.assertGreater(reserve, 0)
            if checkpoint:
                p.checkpoint()
        with Host(*args) as h:
            p = h.portfolio
            self.assertEqual(p.account.pending['X-60']['status'], status)
            h.pause('A', 61)
            p.venue.online = False
            p.stop(62)
            self.assertFalse(p.reconcile(62))
            if checkpoint:
                p.checkpoint()
        with Host(*args) as h:
            p = h.portfolio
            a = p.account
            self.assertEqual((a.control, a.control_time), ('STOPPED', 62))
            with self.assertRaises(ValueError):
                p.clear_stop(61)
            self.assertFalse(h.tick(60, ticks))
            self.assertFalse(p.restart(p.venue, 64))
            self.assertFalse(p.resume(64))
            with self.assertRaises(ValueError):
                h.switch('B', 2, decide, 64, state={})
            p.halt(65)
            if checkpoint:
                p.checkpoint()
        with Host(*args) as h:
            p = h.portfolio
            a = p.account
            self.assertEqual(a.control, 'HALTED')
            for method in (p.stop, p.clear_stop):
                with self.assertRaises(ValueError):
                    method(66)
            self.assertFalse(p.minute(70, ticks, {}))
            self.assertFalse(h.tick(70, ticks))
            self.assertEqual((p.venue.time, a.decision_time), (60, 60))
            self.assertEqual(a.reserved, 0 if status == 'READY' else reserve)
            if status != 'READY':
                self.assertEqual(a.pending['X-60']['status'], status)
                p.cancel('X-60', 70)
            p.venue.trade(71, ticks)
            self.assertTrue(p.reconcile(71))
            self.assertTrue(p.reconcile(71))
            self.assertFalse(a.pending)
            self.assertEqual(a.positions.get('X', {}), {} if status == 'READY' else {'A':2,'B':2})
            p.clear_halt(75)
            p.stop(76)
            p.clear_stop(80)
            if checkpoint:
                p.checkpoint()
        with Host(*args) as h:
            p = h.portfolio
            self.assertTrue(p.account.state['A']['paused'])
            self.assertFalse(h.tick(79, ticks))
            self.assertEqual(p.account.decision_time, 60)
            self.assertFalse(p.account.pending)
            self.assertEqual(calls, [('A',60),('B',60)])
            self.assertTrue(h.tick(80, ticks))
            self.assertEqual(calls[2:], [('B',80)])
