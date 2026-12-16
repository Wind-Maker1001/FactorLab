from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile, ZIP_DEFLATED

from fl2 import updates
from fl2.vision_metrics import DAY
from vision_backfill import backfill
from test_vision_metrics import ASSET, HEADER


def daily(day, count=288):
    text = HEADER + ''.join(f'{day} {i//12:02}:{i%12*5:02}:00,{ASSET},{i},100,5\n' for i in range(count))
    out = BytesIO()
    with ZipFile(out,'w',ZIP_DEFLATED) as z:
        z.writestr(f'{ASSET}-metrics-{day}.csv',text)
    return out.getvalue()


class Backfill(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.calls = []
        self.days = [(date(1970,1,31)+timedelta(days=i)).isoformat() for i in range(3)]

    def run_pass(self,*responses):
        seq = iter(responses)
        def send(method,url):
            self.assertEqual(method,'GET')
            day = url[-14:-4]
            self.assertEqual(url,f'https://data.binance.vision/data/futures/um/daily/metrics/{ASSET}/{ASSET}-metrics-{day}.zip')
            self.calls.append(day)
            entry = next(seq)
            if isinstance(entry,Exception):
                raise entry
            if entry==404:
                return 404,b'not found'
            return 200,entry
        return backfill(self.root,asset=ASSET,start=self.days[0],end='1970-02-04',cutoff=33*DAY+1,
                        transport=send,clock=lambda:34*DAY+len(self.calls))

    def test_missing_partial_and_late(self):
        a,b,c = self.days
        partial = daily(c,287)
        first = self.run_pass(daily(a),404,partial)
        self.assertEqual([r['status'] for r in first['days']],['complete','missing_archive','partial'])
        self.assertEqual(first['days'][2]['missing'],1)
        second = self.run_pass(daily(b),daily(c))
        third = self.run_pass()
        self.assertEqual(self.calls,[a,b,c,b,c])
        self.assertEqual([r['requests'] for r in (first,second,third)],[3,2,0])
        self.assertEqual(second['version'],third['version'])
        for result,n in ((first,287),(second,576)):
            facts = updates.published(self.root,'usdm',result['version'],[ASSET],['1970-02'])['facts']
            self.assertEqual(len(facts),2*n)
        digest = first['days'][2]['raw_sha256']
        self.assertEqual((self.root/'objects'/(digest+'.response')).read_bytes(),partial)
        chain = updates.verify_responses(self.root,'usdm',second['version'])
        self.assertEqual(len(chain),4)
        print('first, recovered',first['version'],second['version'])

    def test_interrupted(self):
        a,b,c = self.days
        with self.assertRaises(ConnectionError):
            self.run_pass(daily(a),ConnectionError())
        report = self.run_pass(daily(b),daily(c))
        self.assertEqual(self.calls,[a,b,b,c])
        self.assertEqual(report['requests'],2)
        self.assertEqual(len(updates.verify_responses(self.root,'usdm',report['version'])),3)

    def test_all_missing_then_empty(self):
        self.assertIsNone(self.run_pass(404,404,404)['version'])
        a,b,c = self.days
        result = self.run_pass(daily(a,0),daily(b),daily(c))
        self.assertEqual(result['days'][0]['missing'],288)
        self.assertEqual(self.run_pass(daily(a))['requests'],1)
