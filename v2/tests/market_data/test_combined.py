from tempfile import TemporaryDirectory
import json
import unittest
from fl2 import updates as u
from test_vision_metrics import archive, decode, ROW, ASSET


class Mixed(unittest.TestCase):
    def test_mixed_chain(self):
        with TemporaryDirectory() as tmp:
            def funding(t):
                raw = json.dumps([dict(symbol=ASSET,fundingTime=t,fundingRate='-0.001')])
                return u.recorded_page(ASSET,'funding',t,t+1,raw,complete=True,received_at=100)
            a = u.update(tmp,'usdm',None,[funding(1)])['version']
            b = u.update(tmp,'usdm',a,[decode(archive(ROW))])['version']
            c = u.update(tmp,'usdm',b,[funding(7)])['version']
            self.assertEqual([len(u.published(tmp,'usdm',v,[ASSET],['1970-01'])['facts']) for v in (a,b,c)],[3,5,8])
            chain = u.verify_responses(tmp,'usdm',c)
            self.assertEqual([e['pages'][0]['stream'] for e in chain],['funding','open_interest','funding'])
            self.assertTrue(all(e['pages'][0]['verified'] for e in chain))
