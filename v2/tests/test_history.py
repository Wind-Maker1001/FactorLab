import json
from math import log
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fl2.history import fact, load, merge, query, resolve, save, window
from fl2.operations import invoke


FIELDS = ['close', 'status', 'session', 'split', 'volume', 'funding_rate']


def batch(*rows, version='v'):
    return dict(meta=dict(source='s', version=version, fields=FIELDS), facts=list(rows))


def request(t=None):
    return dict(source='s', version='v', asset='A', start=0, end=400, fields=FIELDS, cutoff=t)


class HistoryTest(unittest.TestCase):
    def test_split(self):
        base = [fact('A', t, f, v, 1) for t in (60, 120) for f, v in
                [('session', 'open'), ('status', 1), ('split', t//60)]]
        first = fact('A', 120, 'close', 49, 125)
        base += [fact('A', 60, 'close', 100, 61), first, first,
                 fact('A', 120, 'ex_dividend', 1, 40), fact('A', 140, 'payment', 1, 50)]
        def sample(t, price=50):
            return query(batch(*base, fact('A', 120, 'close', price, 180, 1)), **request(t))
        with self.assertRaises(ValueError):
            window(sample(124), 1)
        for t in (125, 179):
            self.assertEqual(sample(t), sample(t, 55))
            self.assertAlmostEqual(window(sample(t), 1)[0], 100*log(.98), places=12)
        self.assertEqual(window(sample(180), 1), [0])

    def test_alias(self):
        def alias(a, code, t, until, known=0):
            return fact(a, t, 'alias', code, known, venue='V', until=until)
        s = batch(alias('A','X',0,100), alias('A','Y',100,300), alias('B','X',200,300),
                  alias('B','Z',100,300,201))
        for code, t, expected in [('X',99,'A'), ('X',200,'B'), ('Y',100,'A')]:
            self.assertEqual(resolve(s, 'V', code, t, t), expected)
        for code, t in [('X',100), ('Z',200)]:
            with self.assertRaises(ValueError):
                resolve(s, 'V', code, t, t)

    def test_grid(self):
        from datetime import datetime
        times = [int(datetime.fromisoformat(x).timestamp()*1000) for x in
                 ['2026-03-06T16:00-05:00','2026-03-07T16:00-05:00',
                  '2026-03-09T16:00-04:00','2026-03-10T16:00-04:00']]
        a,b,c,d = times
        s = batch(*(fact('A', t, 'session', 'closed' if t == b else 'open', 0) for t in times),
                  fact('A', a, 'volume', 0, a), fact('A', a, 'close', 5, a),
                  fact('A', d, 'status', 0, d), fact('A', d, 'close', 5, d))
        result = query(s, **(request(d) | {'end':d+1}))
        self.assertEqual(c-a, 71*3600000)
        for issue in [[b,'close','closed'], [c,'close','missing'], [d,'status','suspended_or_vendor_fill']]:
            self.assertIn(issue, result['issues'])
        self.assertIn(fact('A', a, 'volume', 0, a), result['rows'])
        with self.assertRaises(ValueError):
            window(result, 1)

    def test_conflict(self):
        r = fact('A', 1, 'close', 10)
        other = fact('B', 1, 'close', 3, 1)
        s = batch(r, r, other, fact('A', 2, 'close', 2, 2), fact('A', 2, 'close', 3, 2))
        self.assertEqual(query(s, **request())['rows'], [r])
        self.assertEqual(query(s, **request(3))['rows'], [])
        self.assertEqual(query(s, **(request(3) | {'asset':'B'}))['rows'], [other])
        self.assertEqual(query(s, **request()), query(batch(*reversed(s['facts'])), **request()))

    def test_settlement(self):
        s = batch(fact('A',100,'funding_rate',0,105), fact('A',350,'funding_rate',1,350),
                  fact('A',200,'preview',3,1))
        self.assertEqual([len(query(s, **request(t))['rows']) for t in (100,104,105,350,351)],
                         [0,0,1,1,2])

    def test_snapshot_cli(self):
        a,b,c,d = [fact('A',t,'close',v,k,rev,partition=str(t//10)) for t,v,k,rev in
                   [(1,4,2,0),(11,5,12,0),(21,6,22,0),(1,7,22,1)]]
        initial = batch(a,b)
        full = merge(batch(a,b,c,d))
        self.assertEqual(full, merge(initial, batch(b,c,d), initial))
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            save(p/'old', initial)
            with self.assertRaises(TypeError):
                save(p/'failed', {1:object()})
            self.assertFalse((p/'failed/result.json').exists())
            self.assertEqual(load(p/'old'), initial)
            save(p/'new', full)
            path = p/'slice.json'
            path.write_text(json.dumps(dict(snapshot=str(p/'new'), **request(22))))
            out = p/'out'
            raw = subprocess.check_output([sys.executable, '-I', '-m', 'fl2.operations', 'market.slice',
                                           json.dumps(dict(output=str(out), request=str(path)))])
            self.assertEqual(json.loads(raw)['result'], query(full, **request(22)))
            self.assertEqual(load(out), json.loads(raw)['result'])
            op = invoke(dict(op='discover', version=1))['operations']['market.import']
            if not op['available']:
                self.assertEqual(invoke(dict(op='market.import', version=1, args={'output':tmp}))['error'],
                                 'missing_dependency')
