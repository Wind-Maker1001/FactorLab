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

    def test_mapping_revision(self):
        x = fact('A', 0, 'alias', 'X', 0, venue='V', until=300)
        y = dict(x, revision=1, available_at=150, value='Y')
        short = dict(y, value='X', until=100)
        for new in (y, short, dict(x, value='Y')):
            for s in (batch(x, new), batch(new, x), merge(batch(new), batch(x, new), batch(x))):
                q = query(s, **dict(request(150), fields=['alias']))
                if new['revision']:
                    self.assertEqual(resolve(s, 'V', 'X', 120, 149), 'A')
                    self.assertEqual(q['rows'], [new])
                else:
                    self.assertEqual(q['issues'], [[0, 'alias', 'conflict']])
                    with self.assertRaisesRegex(ValueError, 'conflict'):
                        resolve(s, 'V', 'Y', 120, 150)
                with self.assertRaises(ValueError):
                    resolve(s, 'V', 'X', 120, 150)
        self.assertEqual(resolve(batch(x, y), 'V', 'Y', 120, 150), 'A')
        self.assertEqual(resolve(batch(x, short), 'V', 'X', 99, 150), 'A')
        with self.assertRaises(ValueError):
            resolve(batch(x, short), 'V', 'X', 100, 150)
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            resolve(batch(x, dict(x, asset='B')), 'V', 'X', 199, 150)
        s = batch(x, dict(x, venue='W'), dict(x, available_at=200, value='Y'),
                  dict(x, asset='B', value='Z'), dict(x, asset='B', value='Q'))
        self.assertEqual(resolve(s, 'V', 'X', 120, 150), 'A')

    def test_uncertain_session(self):
        def bar(t, price):
            return [fact('A', t, f, v, t) for f, v in [('close', price), ('status', 1),
                    ('session', 'open'), ('split', 1), ('volume', 0)]]
        ends = bar(60, 100) + bar(180, 121)
        for status in (0, 1):
            for session in ([], [fact('A', 120, 'session', 'unknown', 120)]):
                mid = [fact('A', 120, 'status', status, 120), fact('A', 120, 'close', 110, 120)] + session
                for s in (batch(*ends, *mid), merge(batch(*mid), batch(*ends), batch(*mid))):
                    with self.assertRaisesRegex(ValueError, '120'):
                        window(query(s, **request(200)), 1)
                recovered = batch(*ends, *mid, *bar(240, 121))
                self.assertEqual(window(query(recovered, **request(250)), 1), [0])
        gap = batch(*ends, fact('A', 120, 'session', 'closed', 120),
                    fact('A', 130, 'funding_rate', '-0.001', 130), fact('B', 140, 'status', 0, 140))
        self.assertEqual(window(query(gap, **request(200)), 1), [100*log(1.21)])

    def test_closed_revision_conflict(self):
        for field, value in [('close', 110), ('status', 1)]:
            data = batch(fact('A', 120, 'session', 'closed', 0),
                         fact('A', 120, field, None, 200), fact('A', 120, field, value, 210),
                         fact('A', 120, field, None, 220, 1))
            for cutoff, reason in [(200, 'missing'), (210, 'conflict'), (220, 'missing')]:
                result = query(data, **request(cutoff))
                self.assertEqual([i for i in result['issues'] if i[0] == 120],
                                 [[120, field, reason], [120, 'close', 'closed']])
                self.assertFalse(any(r['field'] == field for r in result['rows']))

    def test_calendar_visibility(self):
        def bar(t, price):
            return [fact('A', t, f, v, t) for f, v in
                    [('session', 'open'), ('status', 1), ('close', price), ('split', 1)]]
        base = batch(*bar(30, 80), *bar(60, 100), *bar(180, 121), fact('A', 120, 'session', 'closed', 0))
        fix = batch(*(dict(r, available_at=210, revision=1) for r in bar(120, 110)))
        for cutoff in (180, 200, 209, 210):
            args = dict(request(cutoff), end=201)
            clean = query(base, **args)
            for snap in (merge(base, fix, base), batch(*fix['facts'][::-1], *base['facts'])):
                q = query(snap, **args)
                for sample, times, ratios in [(clean, [30, 60, 180], [1.25, 1.21]),
                        (q, [60, 120, 180], [1.1, 1.1]) if cutoff == 210 else
                        (q, [30, 60, 180], [1.25, 1.21])]:
                    self.assertEqual([r['time'] for r in sample['rows'] if r['field'] == 'close'][-3:], times)
                    for n in (1, 2):
                        self.assertEqual(len(window(sample, n)), n)
                        for actual, ratio in zip(window(sample, n), ratios[-n:]):
                            self.assertAlmostEqual(actual, 100*log(ratio), delta=1e-12)
        for extra in (fact('A', 120, 'close', None, 120), fact('A', 120, 'close', 110),
                      fact('A', 120, 'close', 110, 120, disclosed_at=210),
                      fact('A', 90, 'session', 'open', 210), fact('A', 60, 'close', 90, 210, 1)):
            q = query(merge(base, batch(extra)), **request(200))
            self.assertEqual(window(q, 2), window(clean, 2))
        for f, v in [('status', 1), ('close', 110)]:
            with self.assertRaisesRegex(ValueError, '120'):
                window(query(merge(base, batch(fact('A', 120, f, v, 200))), **request(200)), 1)

    def test_local_keys(self):
        x = fact('A', 60, 'alias', 'X', 60, venue='V', until=300)
        base = batch(x, fact('A', 60, 'close', 100, 60), fact('B', 60, 'close', 24, 60))
        args = dict(request(200), fields=['alias', 'close'])
        for bad in (False, None, [], {}):
            changes = batch(dict(x, time=120, field=bad), dict(x, time=120, venue=bad, value='Y'))
            for s in (merge(changes, base), batch(*base['facts'], *changes['facts']*2)):
                self.assertEqual(resolve(s, 'V', 'X', 120, 200), 'A')
                q = query(s, **args)
                self.assertEqual(q['rows'], query(base, **args)['rows'])
                self.assertEqual(q['issues'], [[120, None, 'invalid field'], [120, 'alias', 'invalid venue']])
                peer = dict(args, asset='B')
                self.assertEqual(query(s, **peer), query(base, **peer))
            with self.assertRaisesRegex(ValueError, 'invalid fact key'):
                query(batch(dict(x, asset=bad)), **args)

    def test_raw_cli_types(self):
        old = fact('A', 60, 'close', 100, 61)
        new = dict(old, value=99, revision=1, available_at=125)
        peer = dict(old, asset='B', value=24)
        controls = [fact('A', 60, f, v, 60) for f, v in
                    [('is_st', True), ('volume', 0), ('funding_rate', '-0.000000000000001')]]
        cases = [([dict(new, available_at=t)], expected) for t, expected in
                 [(None, 100), (180, 100), (179, 99), (False, None), (True, None)]]
        cases += [([dict(new, **{k: True})], None) for k in ('revision', 'known_until', 'disclosed_at')]
        cases += [([dict(new, time=False)], 100), ([dict(new, value=True), dict(new, value=1)], None)]
        def encode(x):
            return json.dumps(x, sort_keys=True)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root/'slice.json'
            for i, (changes, expected) in enumerate(cases):
                base = batch(old, peer, *controls)
                rows = base['facts'] + changes
                args = dict(request(179), fields=['close', 'volume', 'is_st', 'funding_rate'])
                q = query(batch(*rows), **args)
                self.assertEqual([r['value'] for r in q['rows'] if r['field'] == 'close'],
                                 [] if expected is None else [expected])
                self.assertEqual(bool(q['issues']), expected is None or i == 8)
                for r in controls:
                    self.assertIn(encode(r), list(map(encode, q['rows'])))
                for j, s in enumerate((batch(*rows), batch(*rows[::-1]), merge(base, batch(*rows), base))):
                    self.assertEqual(encode(query(s, **args)), encode(q))
                    self.assertEqual(query(s, **dict(args, asset='B'))['rows'], [peer])
                    (root/'result.json').write_text(encode(s))
                    path.write_text(encode(dict(snapshot=tmp, **args)))
                    out = root/f'out{i}-{j}'
                    raw = subprocess.check_output([sys.executable, '-I', '-m', 'fl2.operations', 'market.slice',
                                                   encode(dict(output=str(out), request=str(path)))])
                    self.assertEqual(encode(json.loads(raw)['result']), encode(q))
                    self.assertEqual(encode(load(out)), encode(q))
