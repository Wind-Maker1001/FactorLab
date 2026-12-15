from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from fl2.portfolio import Portfolio
from fl2.ledger import Pool
from pathlib import Path
from runpy import run_path

_tool = run_path(str(Path(__file__).parents[1] / 'tools' / 'position_audit.py'))
compare = _tool['compare']
inspect_portfolio = _tool['inspect_portfolio']


class Positions(TestCase):
    def setUp(self):
        self.pool = Pool('perp',10000)
        self.pool.time = 120
        self.pool.remote_cursor = 8
        self.pool.positions = {'X':{'A':1,'B':2}}

    def check(self, qty='.003', **kw):
        defaults = dict(venue_unit=1,venue_time=120,report_tail=8)
        return compare(self.pool,[dict(symbol='X',positionSide='BOTH',positionAmt=qty)],**dict(defaults,**kw))

    def test_units_and_side(self):
        self.assertTrue(self.check()['matched'])
        self.assertTrue(self.check(3,venue_unit='.001')['matched'])
        self.assertEqual(self.check('-.003')['positions']['X']['status'],'opposite_direction')
        self.assertEqual(self.check('0')['positions']['X']['delta_lots'],-3)
        for x in (None,'NaN','.00300000000000000000000000000000000001'):
            self.assertFalse(self.check(x)['matched'])
        for kw in [dict(venue_unit=None),dict(venue_unit='0'),dict(venue_time=121),dict(report_tail=9)]:
            self.assertFalse(self.check(**kw)['matched'])

    def test_missing_and_zero(self):
        self.pool.positions.update(Y={'A':2},Z={'A':0})
        rows=[dict(symbol=s,positionSide='BOTH',positionAmt=n) for s,n in [('X',3),('Z',0),('Q',0),('R',2)]]
        def run():return compare(self.pool,rows,venue_unit='.001',venue_time=120,report_tail=8,symbols=['M'])
        result=run()
        self.assertFalse(result['matched'])
        self.assertEqual({k:v['status'] for k,v in result['positions'].items()},
                         dict(X='equal',Y='local_only',Z='equal',Q='venue_only',R='venue_only',M='missing_both'))
        self.assertIsNone(result['positions']['Q']['delta_lots'])
        rows.append(rows[0])
        self.assertIn('duplicate',run()['reason'])
        rows.pop()
        rows[0]['positionSide']='LONG'
        self.assertIn('BOTH',run()['reason'])

    def test_unknown_cut(self):
        with TemporaryDirectory() as root:
            with Portfolio(root,'perp') as p:
                v=p.venue
                ticks={'X':dict(price=100000,volume=5,tradable=True)}
                send=v.send
                def lost(*args):
                    send(*args)
                    raise ConnectionError
                with patch.object(v,'send',lost),self.assertRaises(ConnectionError):
                    p.minute(60,ticks,{'X':{'A':1,'B':2}})
                before=p.dump(),p.db.total_changes,v.db.total_changes
                r=inspect_portfolio(p,symbols=['X'])
                self.assertEqual(r['local_time'],r['venue_time'])
                self.assertNotEqual(r['local_cursor'],r['report_tail'])
                self.assertEqual(r['reason'],'incomparable observation cut')
                self.assertEqual(before,(p.dump(),p.db.total_changes,v.db.total_changes))
                self.assertEqual(p.account.pending['X-60']['status'],'UNKNOWN')
                self.assertGreater(p.account.reserved,0)
            with Portfolio(root,'perp') as p:
                self.assertFalse(inspect_portfolio(p)['matched'])
                self.assertEqual(p.account.pending['X-60']['status'],'UNKNOWN')

    def test_actual_exchange(self):
        with TemporaryDirectory() as root,Portfolio(root,'perp') as p:
            ticks={'X':dict(price=100000,volume=5,tradable=True)}
            p.minute(60,ticks,{'X':{'A':1,'B':2}})
            self.assertFalse(inspect_portfolio(p)['matched'])
            p.minute(120,ticks,{})
            self.assertTrue(inspect_portfolio(p)['matched'])
            self.assertEqual(inspect_portfolio(p)['positions']['X']['venue_lots'],3)
