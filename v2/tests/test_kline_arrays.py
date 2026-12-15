from importlib.util import find_spec
from runpy import run_path
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fl2 import updates as u

collect = run_path(str(Path(__file__).parents[1] / 'tools' / 'usdm_collect.py'))['collect']

H = u.HOUR
PRICE = '1.500000000000000000000000000000000001'


def bar(t=0):
    return [t,'1.000','2','1',PRICE,'8',t+H-1,'12',3,'2','3','0']


def batch(text, received=H):
    return u.recorded_page('SYN','bars_1h',0,H,text,complete=True,received_at=received)


@unittest.skipUnless(find_spec('pyarrow'), 'requires PyArrow')
class Arrays(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_raw_identity_and_economics(self):
        raw = ' \n' + json.dumps([bar()]) + '\r\n'
        texts = [raw,raw.strip(),raw.replace('"0"]','"9"]'),raw.replace(PRICE,PRICE[:-1]+'2')]
        parent = None
        bindings = []
        for text in texts:
            receipt = u.update(self.root,'usdm',parent,[batch(text)])
            self.assertNotEqual(receipt['version'],parent)
            parent = receipt['version']
            binding = receipt['pages'][0]['binding']
            bindings.append(binding)
            digest = sha256(text.encode()).hexdigest()
            self.assertEqual(binding['raw_sha256'],digest)
            self.assertEqual((self.root/'objects'/(digest+'.response')).read_bytes(),text.encode())
        self.assertEqual(len({b['raw_sha256'] for b in bindings}),4)
        self.assertEqual(len({b['facts_sha256'] for b in bindings[:3]}),1)
        self.assertNotEqual(bindings[2]['facts_sha256'],bindings[3]['facts_sha256'])
        chain = u.verify_responses(self.root,'usdm',parent)
        self.assertEqual(len(chain),4)
        self.assertTrue(all(e['pages'][0]['verified'] for e in chain))
        facts = batch(raw)['facts']
        self.assertEqual({r['field']:r['value'] for r in facts},dict(open='1.000',high='2',low='1',close=PRICE,volume='8',quote_volume='12'))
        self.assertTrue(all(r['available_at'] is None and 'disclosed_at' not in r for r in facts))
        (self.root/'objects'/(bindings[0]['raw_sha256']+'.response')).write_bytes(raw.strip().encode())
        with self.assertRaisesRegex(ValueError,'digest mismatch'):
            u.verify_responses(self.root,'usdm',parent)

    def test_invalid(self):
        cases = [[bar()[:-1]], [bar()+['0']], [bar(),{}], [{},bar()]]
        for i,value in [(0,False),(1,'NaN'),(2,PRICE[:-1]+'0'),(3,'0'),(4,1.5),(5,'-1'),
                        (6,H),(7,'Infinity'),(8,-1),(8,True),(9,'-2'),(10,{}),(11,[])]:
            row = bar()
            row[i] = value
            cases.append([row])
        for rows in cases:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                batch(json.dumps(rows))
        with self.assertRaises(ValueError):
            batch(json.dumps([bar()]),H-1)
        with self.assertRaises(ValueError):
            u.recorded_page('SYN','funding',0,H,json.dumps([bar()]),complete=True,received_at=H)

    def test_restart_and_cross_format(self):
        calls = []
        def fetch(asset,start,end):
            calls.append((start,end))
            if len(calls)==2:
                raise ConnectionError('synthetic interruption')
            if start == 2*H:
                return json.dumps([dict(open_time=start,close_time=end-1,open='1',high='2',low='1',
                                        close='2',volume='1',quote_volume='1')]),end
            return ' '+json.dumps([bar(start)])+'\n',end
        def run():
            return collect(self.root,asset='SYN',start=0,end=4*H,cutoff=4*H-1,onboard=0,fetch=fetch)
        with self.assertRaises(ConnectionError):
            run()
        result = run()
        self.assertEqual(calls,[(0,3*H),(H,3*H),(H,3*H),(2*H,3*H)])
        self.assertEqual(result['pending'],[])
        self.assertEqual(run()['pages'],0)
        chain = u.verify_responses(self.root,'usdm',result['version'])
        self.assertEqual(len(chain),3)
        self.assertTrue(all(e['pages'][0]['verified'] for e in chain))
        self.assertEqual(chain[-1]['pages'][0]['next_request']['start'],H)
