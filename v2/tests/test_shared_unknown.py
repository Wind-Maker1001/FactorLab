"""A prior LIVE order fills while a second owner's acceptance is unobserved."""
from decimal import Decimal as D
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

from fl2.exchange import Exchange
from fl2.portfolio import Portfolio


class SharedUnknown(TestCase):
    def test_stock(self):
        self.exercise('stock', 501, 100, D('100.05'))

    def test_perp(self):
        self.exercise('perp', 167, 100000, D('33.39'))

    def exercise(self, asset, capital, price, reserve):
        def ticks(volume):
            return {'A': dict(price=price, volume=volume, tradable=True)}

        states = {'first': {'step': 1}, 'second': {'step': 2}}
        with TemporaryDirectory() as root:
            with Portfolio(root, asset, capital) as p:
                p.minute(60, ticks(5), {'A': {'first': 3}}, states={'first': states['first']})
                self.assertEqual(p.account.reserved, 3*reserve)
                send = p.venue.send

                def lose_reply(*args):
                    send(*args)
                    raise ConnectionError('lost second acceptance')

                # First order stays live; the remaining shared budget funds only two more lots.
                with patch.object(p.venue, 'send', side_effect=lose_reply):
                    with self.assertRaisesRegex(ConnectionError, 'lost second acceptance'):
                        p.minute(120, ticks(0), {'A': {'second': 5}}, states={'second': states['second']})
                self.assertEqual(p.account.pending['A-60']['status'], 'LIVE')
                self.assertEqual(p.account.pending['A-120']['status'], 'UNKNOWN')
                self.assertEqual(p.account.pending['A-120']['owners'], {'second': 2})
                self.assertEqual(p.account.reserved, 5*reserve)
                self.assertEqual(p.account.available, capital-5*reserve)
                p.checkpoint()

            with patch.object(Exchange, 'send', side_effect=AssertionError('unexpected new submission')):
                with Portfolio(root, asset) as p:
                    p.venue.online = False
                    # Disconnection blocks both strategies' decisions, not venue-side matching.
                    self.assertFalse(p.minute(180, ticks(3), {'A': {'first': 0}}, states={'first': {'step': 9}}))
                    self.assertEqual(p.venue.position('A'), 3)
                    self.assertEqual(p.account.position('A'), 0)
                    self.assertEqual(p.account.pending['A-120']['status'], 'UNKNOWN')
                    self.assertEqual(p.account.reserved, 5*reserve)
                    self.assertEqual(p.account.state, states)
                    self.assertEqual(p.account.decision_time, 120)
                    p.venue.online = True
                    self.assertTrue(p.resume(180))
                    self.assertEqual(p.account.positions, {'A': {'first': 3}})
                    self.assertEqual(p.account.flows, {'first': D('-300.15')})
                    self.assertEqual(list(p.account.pending), ['A-120'])
                    self.assertEqual(p.account.pending['A-120']['status'], 'LIVE')
                    self.assertEqual(p.account.reserved, 2*reserve)
                    p.checkpoint()

                with Portfolio(root, asset) as p:
                    self.assertTrue(p.resume(180))
                    self.assertEqual(p.account.reserved, 2*reserve)
                    self.assertTrue(p.minute(240, ticks(5), {}, states={'second': {'step': 3}}))
                    final = p.account.snapshot()
                    self.assertEqual(p.account.positions, {'A': {'first': 3, 'second': 2}})
                    self.assertEqual(p.account.flows, {'first': D('-300.15'), 'second': D('-200.10')})
                    self.assertEqual(p.account.cash, D('0.75' if asset=='stock' else '166.75'))
                    self.assertEqual(D(final['nav']), capital-D('.25'))
                    self.assertEqual(p.account.reserved, 0)
                    self.assertFalse(p.account.pending)

                with Portfolio(root, asset) as p:
                    self.assertTrue(p.resume(300))
                    self.assertEqual(p.account.snapshot(), final)
                    self.assertEqual(p.account.state, {'first': {'step': 1}, 'second': {'step': 3}})
                    self.assertEqual(p.account.count, 2)
                    self.assertEqual(p.venue.position('A'), 5)
                    facts = list(p.venue.facts(0))
                    self.assertEqual(p.account.remote_cursor, facts[-1]['seq'])
                    self.assertEqual([e['oid'] for e in facts if e['kind']=='accept'], ['A-60','A-120'])
                    self.assertEqual([(e['oid'],e['qty']) for e in facts if e['kind']=='fill'],
                                     [('A-60',3),('A-120',2)])


if __name__ == '__main__':
    main()
