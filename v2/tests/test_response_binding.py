import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from importlib.util import find_spec

from fl2 import updates as u


ROW = dict(funding_time=1, funding_rate='0.001', mark_price=10, rate_type='fixed')
RAW = json.dumps([ROW])


def batch(text=RAW, received=8):
    return u.recorded_page('FAKE','funding',0,5,text,complete=True,received_at=received)


@unittest.skipUnless(find_spec('pyarrow'), 'requires pyarrow')
class Binding(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def publish(self, parent, item):
        return u.update(self.root,'usdm',parent,[item])

    def test_binding_chain(self):
        legacy = u.page('FAKE','funding',0,5,[ROW],complete=True,received_at=7)
        v0 = self.publish(None,legacy)['version']
        first = self.publish(v0,batch())
        v1 = first['version']
        self.assertNotEqual(v1,v0)
        self.assertEqual(first['writes'],0)
        self.assertEqual(self.publish(v0,batch()),first)
        self.assertEqual(self.publish(v1,batch(received=12))['version'],v1)
        other = self.publish(v1,batch(RAW+'\n'))
        v2 = other['version']
        self.assertNotEqual(v1,v2)
        self.assertEqual(other['changed'],[])
        self.assertEqual(other['counts']['duplicate'],3)
        self.assertEqual(self.publish(v2,batch())['version'],v2)
        correction = self.publish(v2,batch(json.dumps([ROW | dict(revision=1,mark_price=11)])))
        self.assertEqual(correction['counts']['corrected'],3)
        v3 = correction['version']
        history = u.verify_responses(self.root,'usdm',v3)
        self.assertEqual([h['version'] for h in history],[v3,v2,v1,v0])
        self.assertEqual([h['pages'][0]['verified'] for h in history],[True,True,True,False])
        a,b = [h['pages'][0]['binding'] for h in history[1:3]]
        self.assertEqual(a['facts_sha256'],b['facts_sha256'])
        self.assertNotEqual(a['raw_sha256'],b['raw_sha256'])
        for v in (v0,v3):
            snapshot = u.published(self.root,'usdm',v,['FAKE'],['1970-01'])
            self.assertTrue(all(f['available_at'] is None and 'disclosed_at' not in f for f in snapshot['facts']))

    def test_evidence_damage(self):
        v1 = self.publish(None,batch())['version']
        v2 = self.publish(v1,batch(RAW+' '))['version']
        parent = u.verify_responses(self.root,'usdm',v1)[0]['pages'][0]['binding']
        path = self.root/'objects'/(parent['raw_sha256']+'.response')
        path.write_bytes(b'[]')
        with self.assertRaisesRegex(ValueError,'digest mismatch'):
            u.verify_responses(self.root,'usdm',v2)
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            u.verify_responses(self.root,'usdm',v2)

    def test_mismatch(self):
        item = batch()
        item['facts'][0]['value'] = '0.9'
        with self.assertRaisesRegex(ValueError,'facts mismatch'):
            self.publish(None,item)
        self.assertFalse((self.root/'current.json').exists())

    def test_body_only(self):
        for body in ({'headers':{},'body':[ROW]}, [ROW | {'headers':{}}], [ROW | {'token':'dummy'}]):
            with self.assertRaises(ValueError):
                batch(json.dumps(body))

    def test_partial_bar(self):
        bar = dict.fromkeys(u.BARS,1) | dict(open_time=0,close_time=u.HOUR-1)
        page = u.recorded_page('FAKE','bars_1h',0,2*u.HOUR,json.dumps([bar]),complete=False,received_at=2*u.HOUR)
        version = self.publish(None,page)['version']
        result = u.verify_responses(self.root,'usdm',version)[0]['pages'][0]
        self.assertEqual(result['next_request']['start'],u.HOUR)
        self.assertTrue(result['verified'])
