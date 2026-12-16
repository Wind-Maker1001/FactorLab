import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs,urlsplit
import unittest

from fl2 import updates as u, partitions
from collect_round import collect_round
from usdm_funding import collect_funding
from vision_backfill import backfill
from test_vision_backfill import daily, ASSET, DAY

H=u.HOUR
B,F,O=[ASSET+'/'+s for s in ('bars_1h','funding','open_interest')]
M='/1970-01'


class Mixed(unittest.TestCase):
    def test_resume(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            calls=[]
            def clock(): return 3*DAY+len(calls)
            def send(method,url):
                parts=urlsplit(url)
                q=parse_qs(parts.query)
                calls.append(parts.path)
                if parts.path.endswith('.zip'):
                    if len(calls)==6: raise ConnectionError()
                    day=parts.path[-14:-4]
                    return 200,daily(day,287 if len(calls)==5 else 288)
                a=int(q['startTime'][0])
                if parts.path.endswith('/klines'):
                    if len(calls)==2: raise ConnectionError()
                    slots={1:[0,2*H],7:[H],8:[3*H]}[len(calls)]
                    self.assertEqual(a,slots[0])
                    rows=[[t,'1','2','1','2','0',t+H-1,'0',0,'0','0','0'] for t in slots]
                else:
                    self.assertTrue(parts.path.endswith('/fundingRate'))
                    if len(calls)==4: raise ConnectionError()
                    slots={3:[100],9:[100,777,4*H-1]}[len(calls)]
                    rows=[dict(symbol=ASSET,fundingTime=t,fundingRate='-0.0001') for t in slots]
                return 200,json.dumps(rows).encode()
            def bars():return collect_round(root,assets={ASSET:0},start=0,end=4*H,cutoff=4*H,transport=send,clock=clock)
            def funding():return collect_funding(root,asset=ASSET,start=0,end=4*H,cutoff=4*H,transport=send,clock=clock)
            def oi():return backfill(root,asset=ASSET,start='1970-01-01',end='1970-01-03',cutoff=2*DAY,transport=send,clock=clock)
            history=[]
            def checkpoint(stream):
                v=json.loads((root/'current.json').read_bytes())['receipt']['version']
                m=u._manifest(root,'usdm',v)
                if history:
                    old=history[-1][1]
                    for name in ('coverage','gaps','parts','oi_calendar'):
                        def others(data):return {k:x for k,x in data.get(name,{}).items() if k.split('/')[1]!=stream}
                        self.assertEqual(others(m),others(old))
                facts=partitions.read(root,'usdm',v,[ASSET],['1970-01'])['facts']
                history.append((v,m,facts))
                return m
            self.assertEqual(bars()['outcomes'][0]['status'],'interrupted')
            self.assertEqual(checkpoint('bars_1h')['gaps'][B+M],[2*H-1])
            with self.assertRaises(ConnectionError): funding()
            self.assertEqual(checkpoint('funding')['coverage'],{B:[[0,3*H]],F:[[0,101]]})
            with self.assertRaises(ConnectionError): oi()
            self.assertEqual(checkpoint('open_interest')['gaps'][O+M],[DAY-300000])
            self.assertEqual(bars()['requests'],2)
            self.assertEqual(checkpoint('bars_1h')['gaps'][B+M],[])
            self.assertEqual(funding()['pages'],1)
            self.assertEqual(checkpoint('funding')['coverage'][F],[[0,4*H]])
            self.assertEqual(oi()['requests'],2)
            final=checkpoint('open_interest')
            self.assertEqual(final['coverage'],{B:[[0,4*H]],F:[[0,4*H]],O:[[0,2*DAY]]})
            self.assertEqual(final['gaps'],{B+M:[],O+M:[]})
            self.assertEqual((bars()['requests'],oi()['requests']),(0,0))
            self.assertEqual(len(calls),11)
            for v,m,facts in history:
                self.assertEqual(partitions.read(root,'usdm',v,[ASSET],['1970-01'])['facts'],facts)
                chain=u.verify_responses(root,'usdm',v)
                self.assertTrue(all(p['verified'] for e in chain for p in e['pages']))
                print(v[:12],len(facts),len(chain))
            self.assertEqual(len(chain),8)
            self.assertEqual(len(facts),4*7+3*3+576*2)
