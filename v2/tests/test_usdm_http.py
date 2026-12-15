import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import parse_qsl, urlsplit

from fl2 import updates
from test_kline_arrays import bar
from importlib.util import find_spec
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / 'tools'))
try:
    from usdm_collect import collect, H
    from usdm_http import hourly_fetch, PageError
finally:
    sys.path.pop(0)


def raw(t):
    return ('  '+json.dumps([bar(t)])+'\r\n').encode()


@unittest.skipUnless(find_spec('pyarrow'), 'requires PyArrow')
class PublicHourly(unittest.TestCase):
    def test_resume(self):
        for failure in (429,418,503,ConnectionError('disconnect')):
            with self.subTest(failure=failure), TemporaryDirectory() as tmp:
                root = Path(tmp)
                calls = []
                now = 0
                def send(method,url):
                    nonlocal now
                    parts = urlsplit(url)
                    self.assertEqual((method,parts.scheme,parts.netloc,parts.path),
                                     ('GET','https','fapi.binance.com','/fapi/v1/klines'))
                    q = dict(parse_qsl(parts.query))
                    calls.append(q)
                    if len(calls)==2:
                        if isinstance(failure,Exception):
                            raise failure
                        return failure,b'[]'
                    now = 3*H+len(calls)
                    return 200,raw(int(q['startTime']))
                def run():
                    return collect(root,asset='SYNUSDT',start=0,end=5*H,cutoff=3*H+100,onboard=1,
                                   fetch=hourly_fetch(transport=send,clock=lambda:now))
                with self.assertRaises(ConnectionError if isinstance(failure,Exception) else PageError) as exc:
                    run()
                if isinstance(exc.exception,PageError):
                    self.assertEqual(exc.exception.status,failure)
                self.assertEqual(len(calls),2)
                first = json.loads((root/'current.json').read_bytes())['receipt']
                self.assertEqual(first['coverage'],{'SYNUSDT/bars_1h':[[H,2*H]]})
                result = run()
                self.assertEqual(result['pending'],[])
                self.assertEqual(run()['pages'],0)
                self.assertEqual(calls,[dict(symbol='SYNUSDT',interval='1h',startTime=str(t),
                                             endTime=str(3*H-1),limit=str(3-t//H)) for t in (H,2*H,2*H)])
                chain = updates.verify_responses(root,'usdm',result['version'])
                self.assertEqual([e['pages'][0]['received_at'] for e in chain],[3*H+3,3*H+1])
                for e,t in zip(chain,(2*H,H),strict=True):
                    digest = e['pages'][0]['binding']['raw_sha256']
                    self.assertEqual((root/'objects'/(digest+'.response')).read_bytes(),raw(t))
                facts = updates.published(root,'usdm',result['version'],['SYNUSDT'],['1970-01'])['facts']
                self.assertTrue(all(f['available_at'] is None and 'disclosed_at' not in f for f in facts))

    def test_receipt_and_unclosed(self):
        with TemporaryDirectory() as tmp:
            for received,t in [(H-1,0),(2*H,H)]:
                fetch = hourly_fetch(transport=lambda *_:(200,raw(t)),clock=lambda:received)
                with self.assertRaises(ValueError):
                    collect(tmp,asset='SYN',start=0,end=2*H,cutoff=H+1,onboard=0,fetch=fetch)
                self.assertFalse((Path(tmp)/'current.json').exists())

    def test_limit(self):
        calls = []
        def send(method,url):
            calls.append(dict(parse_qsl(urlsplit(url).query)))
            return 200,b'[]'
        fetch = hourly_fetch(transport=send,clock=lambda:1501*H)
        with TemporaryDirectory() as tmp:
            result = collect(tmp,asset='SYN',start=0,end=1501*H,cutoff=1501*H,onboard=0,fetch=fetch)
            self.assertEqual(result['pending'],[[0,1501*H]])
        self.assertEqual([(q['startTime'],q['endTime'],q['limit']) for q in calls],
                         [('0',str(1500*H-1),'1500'),(str(1500*H),str(1501*H-1),'1')])
