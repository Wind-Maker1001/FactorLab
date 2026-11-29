"""Offline original-runtime order admission followed by candidate-runtime recovery."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal as D
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from factorlab.trading.contracts import (AccountSnapshot, AssetBalance, Market,
    OrderEvent, OrderSnapshot, OrderStatus as S, Position, Side)
from factorlab.trading.portfolio_execution import (PortfolioExecutor, PortfolioStore,
    ExecutionQuote, InstrumentRules, OrderAbsent)
from factorlab.trading.storage import decode, dumps

NOW = datetime(2026, 11, 24, 15, tzinfo=timezone.utc)


class OfflineBroker:
    def __init__(self):
        self.cash, self.quantity = D(100), D(0)
        self.intent, self.event = None, None
        self.posts, self.mode, self.absent = 0, 'partial', False

    def read_account(self):
        positions = () if not self.quantity else (Position('SPY',self.quantity,D(10),D(10),'USD'),)
        orders = () if self.event is None or self.event.status == S.FILLED else (
            OrderSnapshot(self.intent,self.event.status,self.event.cumulative_filled_quantity),)
        return AccountSnapshot(Market.ALPACA_US_EQUITY,'offline',
            (AssetBalance('USD',self.cash),),positions,orders,NOW,True)

    def query_order(self, identity):
        if self.absent or self.event is None:
            raise OrderAbsent(identity)
        return self.event

    def confirm(self, quantity, status):
        prior = D(0) if self.event is None else self.event.cumulative_filled_quantity
        delta = quantity-prior
        self.quantity += delta
        self.cash -= delta*D(10)
        self.event = OrderEvent(self.intent.client_order_id,'offline-'+self.intent.client_order_id,
            status,quantity,D(10) if delta else None,NOW,'OFFLINE_TEST_DOUBLE',
            str(status)+':'+str(quantity),D(0))
        return self.event

    def submit_order(self, intent):
        self.posts += 1
        self.intent = intent
        if self.mode == 'partial':
            return self.confirm(intent.quantity/2,S.PARTIALLY_FILLED)
        if self.mode == 'unknown':
            self.confirm(D(0),S.SUBMITTED)
            raise TimeoutError('offline lost acknowledgement')
        self.confirm(intent.quantity,S.FILLED)
        raise SystemExit('offline crash after fill before acknowledgement')


def run(executor, identity):
    return executor.run_once(identity,equity=D(100),now=NOW,
        quotes={'SPY':ExecutionQuote('SPY',D(10),D(10),NOW,NOW,'2026-11-24','offline')},
        rules={'SPY':InstrumentRules(D('.001'),D(1))})


def phase(directory, action, case):
    state = directory/'broker.json'
    broker=OfflineBroker()
    if action == 'resume':
        saved=decode(json.loads(state.read_text()))
        broker.__dict__.update(saved['broker'])
    store=PortfolioStore(directory/'portfolio.sqlite3')
    executor=PortfolioExecutor(broker,store,clock=lambda:NOW)
    try:
        if action == 'prepare':
            broker.mode=case
            store.capital_policy.configure(account_id='offline',currency='USD',budget=D(100),fee_rate=D(0))
            executor.allocate(account_id='offline',strategy_id='owner',allocation_id='original',
                capital=D(100),initial_cash=D(100),official_equity=D(100))
            store.capital_policy.bind(account_id='offline',strategy_id='owner',
                instance_id='owner',allocation_id='original')
            identity=executor.create(account_id='offline',strategy_id='owner',strategy_version='1',
                trading_session='2026-11-24',weights={'SPY':D('.5')},owned_symbols=('SPY',),now=NOW)
            try:
                run(executor,identity)
                run(executor,identity)
            except SystemExit:
                if case != 'lost_ack':
                    raise
            if broker.posts != 1:
                raise ValueError('legacy fixture must admit one original POST')
            state.write_text(dumps(dict(identity=identity,broker=broker.__dict__)))
            return dict(case=case,prepared=True)
        identity=saved['identity']
        original=broker.intent.client_order_id
        reserved=store.cash('offline','owner')
        if case == 'unknown':
            broker.absent=True
            run(executor,identity)
            if store.cash('offline','owner') != reserved or broker.posts != 1:
                raise ValueError('original-ID absence released reservation or retried POST')
            broker.absent=False
        if broker.event.status != S.FILLED:
            broker.confirm(broker.intent.quantity,S.FILLED)
        run(executor,identity)
        run(executor,identity)
        if broker.posts != 1 or broker.intent.client_order_id != original:
            raise ValueError('legacy recovery changed order identity or repeated POST')
        if store.holdings('offline','owner').get('SPY') != D(5):
            raise ValueError('legacy fill ownership was lost or duplicated')
        if store.cash('offline','owner',reserve=False) != D(50):
            raise ValueError('legacy cash projection changed')
        return dict(case=case,original_order_preserved=True,offline_posts=broker.posts,
            final_quantity='5',final_cash='50',official_network_requests=0)
    finally:
        store.close()


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--previous-python',type=Path)
    parser.add_argument('--replacement-python',type=Path)
    parser.add_argument('--phase',choices=['prepare','resume'])
    parser.add_argument('--directory',type=Path)
    parser.add_argument('--case',choices=['partial','unknown','lost_ack'])
    args=parser.parse_args()
    if args.phase:
        print(json.dumps(phase(args.directory,args.phase,args.case)))
    else:
        results=[]
        with tempfile.TemporaryDirectory(prefix='p11-legacy-orders-') as directory:
            for case in ('partial','unknown','lost_ack'):
                root=Path(directory)/case
                root.mkdir()
                for action,python in (('prepare',args.previous_python),('resume',args.replacement_python)):
                    output=subprocess.check_output([str(python),str(Path(__file__).resolve()),
                        '--phase',action,'--directory',str(root),'--case',case],text=True,timeout=120)
                results.append(json.loads(output))
        print(json.dumps(results,indent=2))
