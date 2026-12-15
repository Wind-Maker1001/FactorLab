import json
import unittest
from importlib.util import find_spec
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

if find_spec('pyarrow'):
    import pyarrow as pa
    import pyarrow.parquet as pq
from fl2 import history, partitions, updates as u


T = 1706745600000  # 2024-02-01 UTC
D = 300000
MONTHS = ['2024-01','2024-02']
SLOTS = [T-2*D,T-D,T,T+D,T+2*D]


def record(t, value=10, **kwargs):
    return dict(observation_time=t,open_interest=value,open_interest_notional=None,**kwargs)


def batch(rows, calendar=None, received=T+4*D):
    return u.recorded_page('SYN','open_interest',SLOTS[0],T+3*D,json.dumps(rows),
                           complete=True,received_at=received,calendar=calendar)


@unittest.skipUnless(find_spec('pyarrow'), 'requires pyarrow')
class Interest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def publish(self, parent, b):
        return u.update(self.root,'usdm',parent,[b])

    def read(self, version):
        return partitions.read(self.root,'usdm',version,['SYN'],MONTHS)

    def test_calendar_and_replay(self):
        rows = [record(SLOTS[0]),record(SLOTS[-1])]
        first = self.publish(None,batch(rows))
        self.assertEqual(first['gaps'],{})
        v1 = first['version']
        second = self.publish(v1,batch(rows,SLOTS))
        self.assertEqual(second['gaps'],{'SYN/open_interest/2024-01':[T-D], 'SYN/open_interest/2024-02':[T,T+D]})
        self.assertEqual(second['writes'],0)
        v2 = second['version']
        self.assertNotEqual(v1,v2)
        self.assertEqual(self.publish(v1,batch(rows,SLOTS)),second)
        self.assertEqual(self.publish(v2,batch(rows,SLOTS,T+6*D))['version'],v2)
        third = self.publish(v2,batch([record(T)]))
        self.assertEqual(third['gaps']['SYN/open_interest/2024-02'],[T+D])
        self.assertEqual(len(self.read(v2)['facts']),4)
        self.assertEqual(len(self.read(third['version'])['facts']),6)
        self.assertTrue(all(h['pages'][0]['verified'] for h in u.verify_responses(self.root,'usdm',third['version'])))

    def test_empty_calendar_month(self):
        r = self.publish(None,batch([],SLOTS))
        self.assertEqual(r['gaps']['SYN/open_interest/2024-01'],SLOTS[:2])
        self.assertEqual(self.read(r['version'])['facts'],[])

    def test_revision(self):
        first = self.publish(None,batch([record(T,available_at=T)]))['version']
        second = self.publish(first,batch([record(T,20,available_at=T+1,disclosed_at=T+5,revision=1)]))['version']
        for version,cutoff,expected in [(first,T+8,10),(second,T+4,10),(second,T+5,20)]:
            view = history.query(self.read(version),source='usdm',version=version,asset='SYN',start=T,end=T+D,
                                 fields=['open_interest'],cutoff=cutoff)
            self.assertEqual(view['rows'][0]['value'],expected)

    def test_legacy(self):
        version = 'a'*64
        dt = datetime.fromtimestamp(T//1000,timezone.utc)
        path = self.root/'oi.parquet'
        pq.write_table(pa.Table.from_pylist([dict(symbol='SYN',observation_time=dt,available_at=dt,
                       open_interest=12.,open_interest_notional=None,unit='BASE_ASSET',notional_unit='USDT',
                       source='BINANCE_VISION_USDM_METRICS')]),path)
        part = dict(path=path.name,sha256=sha256(path.read_bytes()).hexdigest())
        manifest = dict(version_id=version,source_identity=dict(provider='BINANCE_USDM_PUBLIC_MAINNET'),
                        symbols={'SYN':dict(contract=None)},
                        partitions={'SYN/open_interest/2024-02':part})
        folder = self.root/'versions'
        folder.mkdir()
        (folder/(version+'.json')).write_text(json.dumps(manifest),encoding='utf8')
        pages = u.local(self.root,'usdm',version,'SYN','2024-02',T+D)
        self.assertEqual([b['stream'] for b in pages],['open_interest'])
        v = u.update(self.root,'usdm',None,pages)['version']
        snap = self.read(v)
        self.assertEqual(snap['meta']['units']['open_interest'],'BASE_ASSET')
        self.assertEqual(snap['facts'][0]['available_at'],T)
        self.assertNotIn('disclosed_at',snap['facts'][0])

    def test_invalid(self):
        for item in (record(T,-1),record(T,available_at=T-1)):
            with self.assertRaises(ValueError):
                self.publish(None,batch([item]))
        with self.assertRaises(ValueError):
            batch([], [T,T])

    def test_unknown(self):
        v = self.publish(None,batch([record(T)]))['version']
        snap = self.read(v)
        self.assertTrue(all(r['available_at'] is None and 'disclosed_at' not in r for r in snap['facts']))
        view = history.query(snap,source='usdm',version=v,asset='SYN',start=T,end=T+D,fields=['open_interest'],cutoff=T+8*D)
        self.assertEqual(view['issues'],[[T,'open_interest','unknown_availability']])
