from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from fl2 import history, updates
from test_vision_backfill import daily, ASSET, DAY
from vision_backfill import backfill

FIRST, LAST = '1970-01-31','1970-02-01'
OTHER = 'ALTUSDT'


def rewrite(raw, asset, qty):
    dst = BytesIO()
    with ZipFile(BytesIO(raw)) as src, ZipFile(dst,'w') as out:
        name, = src.namelist()
        csv = src.read(name).replace(ASSET.encode(),asset.encode())
        out.writestr(name.replace(ASSET,asset),csv.replace(b',0,100,5',f',{qty},100,5'.encode(),1))
    return dst.getvalue()


class Overlap(unittest.TestCase):
    def test_refresh_restores_bound_archive(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = daily(LAST)
            def refresh(clock):
                return backfill(root,asset=ASSET,start=LAST,end='1970-02-02',cutoff=32*DAY,
                                transport=lambda *_:(200,raw),clock=lambda:clock,overlap=True)['version']
            version = refresh(33*DAY)
            obj = root/'objects'/(sha256(raw).hexdigest()+'.response')
            for clock in (34*DAY,34*DAY):
                obj.unlink()
                self.assertEqual(refresh(clock),version)
                self.assertEqual(len(updates.verify_responses(root,'usdm',version)),1)
            obj.write_bytes(b'damaged')
            pointer = (root/'current.json').read_bytes()
            with self.assertRaisesRegex(ValueError,'response digest mismatch'):
                refresh(35*DAY)
            self.assertEqual((root/'current.json').read_bytes(),pointer)

    def test_complete_day_refresh(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = daily(LAST)
            other = rewrite(old,OTHER,77)
            changed = rewrite(old,ASSET,42)
            calls = []
            def run(asset,*bodies,overlap=False,start=FIRST):
                queue = iter(bodies)
                def send(method,url):
                    calls.append(url.rsplit('/',1)[1])
                    return 200,next(queue)
                result = backfill(root,asset=asset,start=start,end='1970-02-04',cutoff=32*DAY+1,
                                  transport=send,clock=lambda:33*DAY+len(calls),overlap=overlap)
                self.assertEqual(result['requests'],len(bodies))
                return result['version']
            def query(v,asset):
                snap = updates.published(root,'usdm',v,[asset],['1970-02'])
                return history.query(snap,source='usdm',version=v,asset=asset,start=31*DAY,
                                     end=32*DAY,fields=['open_interest'])
            first = run(ASSET,daily(FIRST),old)
            mixed = run(OTHER,other,start=LAST)
            self.assertEqual(run(ASSET),mixed)
            self.assertEqual(run(ASSET,old,overlap=True),mixed)
            new = run(ASSET,changed,overlap=True)
            self.assertNotEqual(new,mixed)
            self.assertEqual(run(ASSET,changed,overlap=True),new)
            self.assertEqual(run(ASSET,old,overlap=True),new)
            self.assertEqual(run(ASSET),new)
            self.assertEqual(run(ASSET,overlap=True,start='1970-02-02'),new)
            self.assertEqual(calls[3:],[f'{ASSET}-metrics-{LAST}.zip']*4)
            for version in (first,mixed):
                self.assertEqual(query(version,ASSET)['rows'][0]['value'],'0')
                self.assertEqual(len(query(version,ASSET)['rows']),288)
            view = query(new,ASSET)
            self.assertEqual(view['issues'],[[31*DAY,'open_interest','conflict']])
            self.assertEqual(len(view['rows']),287)
            self.assertEqual(query(new,OTHER)['rows'],query(mixed,OTHER)['rows'])
            self.assertEqual(query(new,OTHER)['rows'][0]['value'],'77')
            for version,size in ((first,2),(mixed,3),(new,4)):
                chain = updates.verify_responses(root,'usdm',version)
                self.assertEqual(len(chain),size)
                self.assertTrue(all(e['pages'][0]['verified'] for e in chain))
            for body in (old,other,changed):
                obj = root/'objects'/(sha256(body).hexdigest()+'.response')
                self.assertEqual(obj.read_bytes(),body)
            snap = updates.published(root,'usdm',new,[ASSET],['1970-02'])
            self.assertEqual({f['revision'] for f in snap['facts']},{0})
            self.assertEqual(len(snap['facts']),577)
            print('mixed',mixed,'refreshed',new)
