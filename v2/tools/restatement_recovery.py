"""Restore a paid claim after termination between venue commit and account receipt."""
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns
from unittest.mock import patch

from fl2 import actions
from fl2.portfolio import Portfolio


base = dict(asset='ABC',source='fixture',currency='USD',rule='sim_record_close',basis='pre_split_share',
            announced_at=30,disclosed_at=30,cancelled=False,revision=1)
split = dict(base,id='S',type='split',new=2,old=1,effective=180,available_at=360)
dividend = dict(base,id='D',type='cash',amount='1',record=240,effective=300,planned=330,available_at=300)
paid = dict(dividend,revision=2,paid='1',paid_at=330,available_at=330)
root = Path(sys.argv[1])


def step(book, t, rows=()):
    price = 100 if t < 180 else 50 if t < 300 else 49
    book.minute(t,{'ABC':dict(price=price,tradable=True,volume=100)},
                {'ABC':{'x':35,'y':65}} if t==60 else {},actions=rows)


if len(sys.argv)>2:
    with Portfolio(root,'stock',20000) as p:
        for t in [60,120,180,240]:
            step(p,t)
        step(p,300,[dividend])
        step(p,330,[paid])
        p.checkpoint()
        with patch.object(p,'resume',side_effect=lambda *a: os._exit(37)):
            step(p,360,[split])
else:
    root.mkdir()
    assert subprocess.run([sys.executable,'-IB',__file__,str(root),'interrupt']).returncode==37
    with Portfolio(root,'stock') as p:
        assert p.venue.position('ABC')==200 and p.account.position('ABC')==100
        p.resume(360)
        assert p.account.position('ABC')==200 and p.account.receivable==100 and p.account.cash==10095
        assert p.account.actions['D']['owners']=={'x':70,'y':130}
        print('restored',p.account.snapshot())
        with patch.object(actions,'_record',wraps=actions._record) as record:
            step(p,420,[dict(paid,revision=3,paid_at=420,available_at=420)])
            assert p.account.cash==10195 and p.account.receivable==0
            for i in range(1,61):
                step(p,420+i*60)
            assert record.call_count==0
            t0=perf_counter_ns()
            step(p,4080,[dict(split,revision=2,new=3,available_at=4080)])
            elapsed=perf_counter_ns()-t0
            assert record.call_count==1 and p.account.receivable==100 and p.account.cash==10195
            print('ordinary scans 0; correction scans',record.call_count,'correction tick us',elapsed/1000)
        print('PASS restatement recovery',p.account.snapshot())
