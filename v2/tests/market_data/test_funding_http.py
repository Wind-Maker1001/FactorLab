import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import parse_qs, urlsplit

from fl2 import history, updates
from usdm_funding import collect_funding


def event(t, symbol='SYN', **kw):
    return dict(symbol=symbol,fundingTime=t,fundingRate='-0.000123400000000000001') | kw


class Funding(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.calls = []

    def collect(self,*pages,asset='SYN',limit=1000):
        responses = iter(pages)
        def send(method,url):
            parts = urlsplit(url)
            self.assertEqual((method,parts.netloc,parts.path),('GET','fapi.binance.com','/fapi/v1/fundingRate'))
            q = parse_qs(parts.query)
            self.assertEqual(q['endTime'],['99'])
            self.assertEqual(q['symbol'],[asset])
            self.assertEqual(q['limit'],[str(limit)])
            self.calls.append(int(q['startTime'][0]))
            data = next(responses)
            if isinstance(data,Exception):
                raise data
            return 200,(' '+json.dumps(data)+'\r\n').encode()
        return collect_funding(self.root,asset=asset,start=10,end=120,cutoff=100,transport=send,clock=lambda:200,limit=limit)['version']

    def rows(self,v,asset='SYN'):
        return updates.published(self.root,'usdm',v,[asset],['1970-01'])['facts']

    def test_raw(self):
        page = [event(10,markPrice=''),event(17,rateType='Regular',markPrice='3.2100')]
        v = self.collect(page,[event(95,rateType='Special')],[])
        self.assertEqual(self.calls,[10,18,96])
        rows = self.rows(v)
        self.assertEqual(len(rows),9)
        by_key = {(r['time'],r['field']):r['value'] for r in rows}
        self.assertIsNone(by_key[10,'rate_type'])
        self.assertIsNone(by_key[10,'mark_price'])
        self.assertEqual(by_key[17,'mark_price'],'3.2100')
        self.assertEqual(by_key[95,'rate_type'],'Special')
        self.assertEqual(by_key[10,'funding_rate'],page[0]['fundingRate'])
        self.assertTrue(all(r['available_at'] is None and 'disclosed_at' not in r for r in rows))
        self.assertEqual(history._select([r for r in rows if r['field']=='funding_rate'],500)[1],'unknown_availability')
        chain = updates.verify_responses(self.root,'usdm',v)
        digest = chain[-1]['pages'][0]['binding']['raw_sha256']
        self.assertEqual((self.root/'objects'/(digest+'.response')).read_bytes(),(' '+json.dumps(page)+'\r\n').encode())

    def test_invalid(self):
        for obj in [event(10,'OTHER'),event(100),event(10,fundingRate='NaN'),event(10,rateType='other'),
                    event(10,markPrice='-1'),event(10,available_at=10)]:
            with self.assertRaises(ValueError):
                self.collect([obj])
        self.assertFalse((self.root/'current.json').exists())
