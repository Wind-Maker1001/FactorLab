import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from importlib.util import find_spec
from urllib.parse import parse_qs, urlsplit

from fl2 import updates
import sys
sys.path.insert(0, str(Path(__file__).parents[1] / 'tools'))
try:
    from collect_round import collect_round
finally:
    sys.path.pop(0)

H = updates.HOUR


def simulate(root, assets, start, end, replies):
    calls = []
    seq = iter(replies)
    def send(method,url):
        q = parse_qs(urlsplit(url).query)
        calls.append((q['symbol'][0],int(q['startTime'][0]),int(q['endTime'][0])+1))
        item = next(seq)
        if isinstance(item,Exception):
            raise item
        if isinstance(item,int):
            return item,b'[]'
        return 200,json.dumps([[t,'1','2','1','2','1',t+H-1,'2',1,'1','2','0'] for t in item]).encode()
    report = collect_round(root,assets=assets,start=start,end=end,cutoff=end,transport=send,clock=lambda:end+10)
    return report,calls


@unittest.skipUnless(find_spec('pyarrow'), 'requires PyArrow')
class Round(unittest.TestCase):
    def test_interrupted_then_resume(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            assets = {'AAA':0,'BBB':0,'CCC':H}
            r,calls = simulate(root,assets,0,2*H,[[0,H],[0],ConnectionError(),[H]])
            self.assertEqual(r['requests'],4)
            self.assertEqual([o['status'] for o in r['outcomes']],['complete','interrupted','complete'])
            self.assertEqual(calls,[('AAA',0,2*H),('BBB',0,2*H),('BBB',H,2*H),('CCC',H,2*H)])
            old = updates._manifest(root,'usdm',r['version'])
            self.assertEqual(old['coverage']['BBB/bars_1h'],[[0,H]])
            new,calls = simulate(root,assets,0,2*H,[[H]])
            self.assertEqual(calls,[('BBB',H,2*H)])
            current = updates._manifest(root,'usdm',new['version'])
            self.assertEqual(current['parent'],r['version'])
            for symbol in ('AAA','CCC'):
                key = symbol+'/bars_1h/1970-01'
                self.assertEqual(current['parts'][key],old['parts'][key])
            self.assertEqual(current['coverage']['BBB/bars_1h'],[[0,2*H]])
            self.assertEqual(len(updates.verify_responses(root,'usdm',new['version'])),4)

    def test_global_stop(self):
        for status in (418,429):
            with TemporaryDirectory() as tmp:
                assets = {'AAA':0,'BBB':0,'CCC':0}
                r,calls = simulate(tmp,assets,0,H,[[0],status])
                self.assertEqual(r['unattempted'],['CCC'])
                self.assertEqual(len(calls),2)
                self.assertEqual(r['outcomes'][-1]['status'],'rate_limited')
                self.assertEqual(r['version'],r['outcomes'][0]['version'])
                _,calls = simulate(tmp,assets,0,H,[[0],[0]])
                self.assertEqual(calls,[('BBB',0,H),('CCC',0,H)])
