from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile, ZIP_DEFLATED

from fl2 import updates, history, partitions
from fl2.vision_metrics import metrics_page, DAY, STEP

ASSET = 'SYNUSDT'
HEADER = 'create_time,symbol,sum_open_interest,sum_open_interest_value,other\n'
ROW = '1970-01-01 00:00:00,SYNUSDT,12.34000000000000001,76.20,5\n'


def archive(rows, extra=False):
    bio = BytesIO()
    with ZipFile(bio,'w',ZIP_DEFLATED) as z:
        z.writestr('SYNUSDT-metrics-1970-01-01.csv',HEADER+rows)
        if extra:
            z.writestr('other.csv','')
    return bio.getvalue()


def decode(content):
    return metrics_page(ASSET,'1970-01-01',content,acquired_at=DAY+5)


class Vision(unittest.TestCase):
    def test_publish_replay(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            last = '1970-01-01 00:10:00,SYNUSDT,0,,9\n'
            raw = archive(ROW+last)
            first = updates.update(root,'usdm',None,[decode(raw)])
            gaps = first['gaps'][ASSET+'/open_interest/1970-01']
            self.assertEqual((len(gaps),gaps[0],gaps[-1]),(286,STEP,DAY-STEP))
            second = updates.update(root,'usdm',first['version'],[decode(archive(ROW+last+ROW.replace('00:00:00','00:05:00')))])
            self.assertEqual(len(second['gaps'][ASSET+'/open_interest/1970-01']),285)
            snap = partitions.read(root,'usdm',first['version'],[ASSET],['1970-01'])
            self.assertEqual(snap['meta']['units'],dict(open_interest='BASE_ASSET',open_interest_notional='USDT'))
            self.assertEqual(len(snap['facts']),4)
            values = {(r['time'],r['field']):r['value'] for r in snap['facts']}
            self.assertEqual(values[0,'open_interest'],'12.34000000000000001')
            self.assertEqual(values[0,'open_interest_notional'],'76.20')
            self.assertIsNone(values[2*STEP,'open_interest_notional'])
            self.assertTrue(all(r['available_at'] is None and 'disclosed_at' not in r for r in snap['facts']))
            result = history.query(snap,source='usdm',version=first['version'],asset=ASSET,start=0,end=DAY,fields=['open_interest'],cutoff=DAY+100)
            self.assertEqual([r[2] for r in result['issues']],['unknown_availability']*2)
            chain = updates.verify_responses(root,'usdm',second['version'])
            self.assertEqual(len(chain),2)
            page = chain[-1]['pages'][0]
            self.assertEqual(page['received_at'],DAY+5)
            digest = page['binding']['raw_sha256']
            self.assertEqual(digest,sha256(raw).hexdigest())
            obj = root/'objects'/(digest+'.response')
            self.assertEqual(obj.read_bytes(),raw)
            obj.write_bytes(raw+b'X')
            with self.assertRaisesRegex(ValueError,'digest mismatch'):
                updates.verify_responses(root,'usdm',second['version'])

    def test_invalid(self):
        for rows in [ROW.replace('SYN','ALT'),ROW.replace('00:00:00','00:01:00'),ROW.replace('01-01','01-02'),
                     ROW.replace('12.34','-12.34'),ROW.replace('76.20','NaN'),ROW+ROW.replace('76.20','77')]:
            with self.assertRaises(ValueError):
                decode(archive(rows))
        with self.assertRaises(ValueError):
            decode(archive(ROW,True))
        with self.assertRaises(ValueError):
            metrics_page(ASSET,'1970-01-01',archive(ROW),acquired_at=DAY-1)
        with self.assertRaises(ValueError):
            metrics_page('SYNUSDC','1970-01-01',archive(ROW),acquired_at=DAY)

    def test_binding(self):
        for key in ('facts','calendar'):
            with TemporaryDirectory() as tmp:
                batch = decode(archive(ROW))
                batch[key].pop()
                with self.assertRaises(ValueError):
                    updates.update(tmp,'usdm',None,[batch])
