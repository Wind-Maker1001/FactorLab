import json
import shutil
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import simulation_backup as b
from fl2.host import Host


class Backup(TestCase):
    def test_pair(self):
        for asset in ('stock','perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                root=Path(tmp);src=root/'src';src.mkdir();old=root/'old';snap=root/'snap';out=root/'out'
                calls=[]
                def decide(m,now,*args):
                    calls.append(now)
                    return {'A':dict(symbol='X',quantity=2,expires_at=now+60)},dict(last=now)
                def host(path):return Host(path,asset,{'A':(1,decide)})
                ticks={'X':dict(price=100 if asset=='stock' else 100000,volume=2,tradable=True)}
                with self.assertRaises(FileNotFoundError):b.backup(src,asset,old)
                assert not list(src.iterdir())
                with host(src):
                    with self.assertRaises(OSError):b.backup(src,asset,old)
                assert not old.exists()
                b.backup(src,asset,old)
                with host(src) as h:
                    p=h.portfolio;send=p.venue.send
                    def lost(*args):send(*args);raise ConnectionError
                    with patch.object(p.venue,'send',lost):
                        try:h.tick(60,ticks)
                        except ConnectionError:pass
                    p.checkpoint();p.venue.trade(120,ticks)
                connect=sqlite3.connect
                def cut(path,*args,**kw):
                    if Path(path).name==f'{asset}-market.sqlite' and Path(path).parent.name=='pair':raise InterruptedError
                    return connect(path,*args,**kw)
                with patch.object(sqlite3,'connect',cut),self.assertRaises(InterruptedError):b.backup(src,asset,snap)
                assert not snap.exists()
                point=b.backup(src,asset,snap)
                assert point['cursor']==1 and point['tail']==4 and point['decision']==60
                with self.assertRaises(FileExistsError):b.backup(src,asset,snap)
                for name in b._names(asset):
                    bad=shutil.copytree(snap,root/name);(bad/name).unlink()
                    with self.assertRaises(FileNotFoundError):b.restore(bad,out)
                    shutil.copyfile(old/name,bad/name)
                    with self.assertRaisesRegex(ValueError,'content mismatch'):b.restore(bad,out)
                    assert not out.exists()
                bad=shutil.copytree(snap,root/'bad');manifest=bad/'manifest.json';data=json.loads(manifest.read_text());data['point']['decision']=61;manifest.write_text(json.dumps(data))
                with self.assertRaisesRegex(ValueError,'point mismatch'):b.restore(bad,out)
                with patch.object(b,'_publish',side_effect=InterruptedError),self.assertRaises(InterruptedError):b.restore(snap,out)
                assert not out.exists()
                publish=b._publish
                def race(stage,target):target.mkdir();publish(stage,target)
                with patch.object(b,'_publish',race),self.assertRaises(OSError):b.restore(snap,out)
                assert not list(out.iterdir());out.rmdir()
                with self.assertRaises(FileExistsError):b.restore(snap,src)
                assert b.restore(snap,out)==point
                with host(out) as h:
                    p=h.portfolio;a=p.account
                    assert a.pending['X-60']['status']=='UNKNOWN' and a.reserved>0
                    with patch.object(p.venue,'send',side_effect=AssertionError):
                        assert h.tick(180,ticks) and not h.tick(180,ticks)
                    assert calls==[60,180] and not a.pending and not a.reserved
                    assert a.position('X')==p.venue.position('X')==2 and str(a.fees)=='0.10'
                    assert p.db.execute("select count(*) from events where json_extract(body,'$.kind')='fill'").fetchone()==(1,)
                print(asset,point,calls)
