"""Terminate a writer after durable recognition and recover in a different process."""
from decimal import Decimal
import os
from pathlib import Path
import subprocess
import sys

from fl2.portfolio import Portfolio


terms = dict(id='D', asset='A', source='fixture', currency='USD', rule='sim_record_close',
             basis='pre_split_share', type='cash', amount='1', announced_at=10, available_at=30,
             disclosed_at=30, cancelled=False, revision=1, record=120, effective=180, planned=300)


def tick(p):
    return {'A':dict(price=p,volume=100,tradable=True)}


root = Path(sys.argv[1])
if len(sys.argv)>2:
    with Portfolio(root,'stock',20000) as book:
        book.minute(60,tick(100),{'A':{'client':100}})
        book.minute(120,tick(100),{})
        book.checkpoint()
        book.minute(180,tick(99),{},actions=[terms])
        assert book.account.receivable==100
        os._exit(37)
root.mkdir()
assert subprocess.run([sys.executable,'-IB',__file__,str(root),'interrupt']).returncode==37
with Portfolio(root,'stock') as book:
    pool = book.account
    assert pool.receivable==100 and pool.available==Decimal('9995')
    book.minute(240,tick(99),{'A':{'client':0}})
    book.minute(300,tick(99),{})
    assert pool.position('A')==0 and pool.receivable==100
    cash = pool.cash
    paid = dict(terms,revision=2,paid_at=360,available_at=360,paid='1')
    book.minute(360,tick(99),{},actions=[paid])
    book.minute(420,tick(99),{},actions=[paid])
    assert pool.cash==cash+100 and pool.receivable==0
    print('PASS exit 37 after recognition, payment after liquidation, duplicate', pool.snapshot())
