from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import sqlite3
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import simulation_backup as b
from fl2.host import Host


class Dual(TestCase):
    def test_dual(self):
        for control in ('STOPPED','HALTED'):
            with self.subTest(control=control), TemporaryDirectory() as tmp:
                root=Path(tmp);src=root/'src';src.mkdir();snap=root/'snap';out=root/'out'
                calls=[]
                def decide(m,now,*args):
                    calls.append((m,now))
                    return {'A':dict(symbol='X',quantity=2,expires_at=now+60)},dict(last=now)
                def host(path,a):return Host(path,a,{'A':(1,decide)},cash=10000)
                def tick(h,a,t):return h.tick(t,{'X':dict(price=100 if a=='stock' else 100000,volume=2,tradable=True)})
                expected={a:dict(cash='10000',instances={'A':dict(version=1,inputs={})}) for a in ('stock','perp')}
                with host(src,'stock') as h:
                    tick(h,'stock',60);tick(h,'stock',120)
                    (h.portfolio.stop if control=='STOPPED' else h.portfolio.halt)(121)
                with host(src,'perp') as h:
                    p=h.portfolio;send=p.venue.send
                    def lost(*args):send(*args);raise ConnectionError
                    with patch.object(p.venue,'send',lost):
                        try:tick(h,'perp',60)
                        except ConnectionError:pass
                for a in expected:
                    with host(src,a),self.assertRaises(OSError):b.backup_dual(src,snap)
                    assert not snap.exists()
                    b.backup(src,a,root/a)
                    with self.assertRaisesRegex(ValueError,'dual market'):b.restore_dual(root/a,out,expected)
                connect=sqlite3.connect;checked=[]
                def cut(path,*args,**kw):
                    if Path(path).parent.name=='pair':
                        for a in expected:
                            with self.assertRaises(OSError):host(src,a)
                        checked.append(Path(path).name)
                        if len(checked)==4:raise InterruptedError
                    return connect(path,*args,**kw)
                with patch.object(sqlite3,'connect',cut),self.assertRaises(InterruptedError):b.backup_dual(src,snap)
                assert checked==[f'{a}-{s}.sqlite' for a in expected for s in ('pool','market')] and not snap.exists()
                points=b.backup_dual(src,snap)
                assert [points[a]['decision'] for a in expected]==[120,60]
                with self.assertRaises(ValueError):b.restore(snap,out)
                for wrong in ({'stock':expected['stock']},dict(expected,perp=dict(expected['perp'],cash='20000')),dict(expected,stock=dict(cash='10000',instances={'A':dict(version=2,inputs={})}))):
                    with self.assertRaisesRegex(ValueError,'configuration'):b.restore_dual(snap,out,wrong)
                with patch.object(b,'_publish',side_effect=InterruptedError),self.assertRaises(InterruptedError):b.restore_dual(snap,out,expected)
                assert not out.exists()
                with self.assertRaises(FileExistsError):b.restore_dual(snap,src,expected)
                assert b.restore_dual(snap,out,expected)==points
                calls.clear()
                with ExitStack() as stack:
                    hs={a:stack.enter_context(host(out,a)) for a in expected}
                    for a,h in hs.items():assert b._point(h.portfolio)==points[a]
                    s=hs['stock'].portfolio.account
                    assert s.control==control and s.position('X')==2 and not tick(hs['stock'],'stock',180)
                    p=hs['perp'].portfolio
                    assert p.account.pending['X-60']['status']=='UNKNOWN' and p.account.reserved>0
                    with patch.object(p.venue,'send',side_effect=AssertionError):
                        assert tick(hs['perp'],'perp',180) and not tick(hs['perp'],'perp',180)
                    assert calls==[('perp',180)] and not p.account.pending and not p.account.reserved
                    assert p.account.position('X')==2 and str(p.account.fees)=='0.10'
                    print(control,checked,calls)
