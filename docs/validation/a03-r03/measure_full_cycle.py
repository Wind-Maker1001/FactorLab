"""Offline synthetic measurements through real runtime and financial entrypoints."""
import argparse
import bisect
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import json
from pathlib import Path
import platform
import sqlite3
import sys
import tempfile
import time
from types import SimpleNamespace
from urllib.parse import urlparse, parse_qs
import psutil

parser = argparse.ArgumentParser()
parser.add_argument('--source', required=True)
parser.add_argument('--output', required=True)
parser.add_argument('--sizes', default='2000,20000,100000')
args = parser.parse_args()
sys.path.insert(0, args.source)
from factorlab.integrations.alpaca import AlpacaConfig, PaperHTTP
from factorlab.integrations.alpaca import cloud_runtime as runtime
from factorlab.integrations.alpaca.adapter import intent_from_order, OrderNotFound
from factorlab.integrations.alpaca.disaster_recovery import recover_paper
from factorlab.integrations.alpaca.portfolio import AlpacaPortfolioRunner
from factorlab.trading.portfolio_execution import PortfolioStore
from factorlab.trading.contracts import OrderSnapshot, OrderStatus, OrderEvent
from factorlab.trading.state import OrderRecord
from factorlab.trading.storage import dumps

NOW = datetime(2026, 12, 10, 15, tzinfo=timezone.utc)
START = datetime(2020, 1, 1, tzinfo=timezone.utc)
runtime.now = lambda: NOW
counts = Counter()
connections = []
measuring = False
connect = sqlite3.connect
class Cursor(sqlite3.Cursor):
    def fetchone(self):
        row = super().fetchone()
        if measuring and self.description is not None and row is not None: counts['sqlite_returned_rows'] += 1
        return row
    def fetchall(self):
        rows = super().fetchall()
        if measuring and self.description is not None: counts['sqlite_returned_rows'] += len(rows)
        return rows
    def fetchmany(self, size=1):
        rows = super().fetchmany(size)
        if measuring and self.description is not None: counts['sqlite_returned_rows'] += len(rows)
        return rows
    def __next__(self):
        row = super().__next__()
        if measuring and self.description is not None: counts['sqlite_returned_rows'] += 1
        return row
class Connection(sqlite3.Connection):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        connections.append(self)
        self.set_progress_handler(self.progress, 100)
        self.set_trace_callback(self.trace)
    def progress(self):
        if measuring: counts['sqlite_vm_steps_100'] += 1
        return 0
    def trace(self, sql):
        if measuring and sql.lstrip().upper().startswith('SELECT'): counts['sqlite_selects'] += 1
    def cursor(self, factory=Cursor): return super().cursor(factory)
    def execute(self, *a, **kw): return self.cursor().execute(*a, **kw)
    def executemany(self, *a, **kw): return self.cursor().executemany(*a, **kw)
sqlite3.connect = lambda *a, **kw: connect(*a, **dict(kw, factory=Connection))
loads = json.loads
def counted_loads(*a, **kw):
    if measuring: counts['json_decodes'] += 1
    return loads(*a, **kw)
json.loads = counted_loads

class Broker:
    def __init__(self, n):
        self.rows, self.fills = [], []
        self.calls = self.returned = 0
        for i in range(n):
            key = f'{i:06d}'
            at = (START + timedelta(seconds=i)).isoformat()
            side = 'buy' if i % 2 == 0 else 'sell'
            self.rows.append(dict(id='exchange-'+key, client_order_id=key, symbol='AAPL', side=side,
                type='limit', qty='0.1', limit_price='100', filled_qty='0.1', filled_avg_price='100',
                time_in_force='day', status='filled', created_at=at, submitted_at=at, updated_at=at, filled_at=at))
            self.fills.append(dict(id='fill-'+key, order_id='exchange-'+key, transaction_time=at,
                qty='0.1', price='100', side=side, symbol='AAPL'))
        self.times = [r['submitted_at'] for r in self.rows]
        self.ids = {r['id']: i for i, r in enumerate(self.fills)}
    def __call__(self, method, path, params, body):
        assert method == 'GET'
        self.calls += 1
        if path == '/v2/account':
            return 200, dict(id='synthetic',currency='USD',cash='1000',equity='1000',buying_power='1000',
                status='ACTIVE',trading_blocked=False,account_blocked=False)
        if path in ('/v2/positions', '/v2/account/activities', '/v2/corporate_actions/announcements'): return 200, []
        if path == '/v2/account/activities/FILL':
            lo = bisect.bisect_right(self.times,params['after']) if params.get('after') else 0
            hi = bisect.bisect_left(self.times,params['until']) if params.get('until') else len(self.fills)
            if params.get('page_token'): lo = max(lo,self.ids[params['page_token']]+1)
            rows = self.fills[lo:min(hi,lo+params['page_size'])]
        elif path == '/v2/orders':
            lo = bisect.bisect_right(self.times,params['after']) if params.get('after') else 0
            hi = bisect.bisect_left(self.times,params['until']) if params.get('until') else len(self.rows)
            rows = [] if params.get('status') == 'open' else list(reversed(self.rows[max(lo,hi-params['limit']):hi]))
        elif path == '/v2/orders:by_client_order_id': rows = self.rows[int(params['client_order_id'])]
        elif path.startswith('/v2/orders/'): rows = self.rows[int(path.rsplit('-',1)[1])]
        else: raise AssertionError(path)
        self.returned += len(rows) if isinstance(rows,list) else 1
        return 200, rows

def market_request(url, headers, timeout):
    path = urlparse(url).path
    if path == '/v2/calendar':
        query = parse_qs(urlparse(url).query)
        start = datetime.fromisoformat(query['start'][0]).date()
        end = datetime.fromisoformat(query['end'][0]).date()
        rows = []
        while start <= end:
            if start.weekday() < 5: rows.append(dict(date=start.isoformat(),open='09:30',close='16:00'))
            start += timedelta(days=1)
        data = rows
    elif path == '/v2/clock': data = dict(is_open=True)
    elif path == '/v2/stocks/quotes/latest':
        data = dict(quotes={'AAPL':dict(t=NOW.isoformat(),bp=100,ap=100)})
    else: raise AssertionError(path)
    return SimpleNamespace(status=200,headers={},data=data)

results = []
def measure(name, n, broker, action, repeats):
    global measuring
    for iteration in range(repeats):
        counts.clear(); broker.calls = broker.returned = 0
        cpu = time.process_time(); wall = time.perf_counter(); measuring = True
        try: action()
        finally: measuring = False
        results.append(dict(scenario=name,history=n,iteration=iteration,wall_seconds=time.perf_counter()-wall,
            cpu_seconds=time.process_time()-cpu,rss_bytes=psutil.Process().memory_info().rss,
            requests=broker.calls,returned_records=broker.returned,**counts))
        Path(args.output).write_text(json.dumps(dict(platform=platform.platform(),python=sys.version,
            sqlite=sqlite3.sqlite_version,sqlite_work_unit='progress callback per 100 VM instructions; partial final block excluded',
            rss_scope='whole process including resident synthetic broker history',results=results),indent=2))
        print(n,name,iteration,results[-1]['wall_seconds'],flush=True)

for n in map(int,args.sizes.split(',')):
    assert n % 2 == 0
    broker = Broker(n)
    with tempfile.TemporaryDirectory(prefix='a03-r03-cycle-') as temporary:
        root = Path(temporary)
        supervisor = runtime.Supervisor(root,AlpacaConfig('offline','offline'),symbols=('AAPL',),interval=0)
        supervisor.adapter.http = runtime.ObservationHTTP(AlpacaConfig('offline','offline'),transport=broker)
        supervisor.adapter.clock = lambda: NOW
        supervisor.client.request = market_request
        supervisor.client.now = lambda: NOW
        raw = supervisor.adapter.store
        with raw.transaction():
            for row, fill in zip(broker.rows,broker.fills):
                raw.activity(fill); raw.admit(intent_from_order(row),D(100))
                raw.save_order(row['client_order_id'],row); raw.mark_reconciled(row['client_order_id'],True)
            raw.put('account_id','synthetic'); raw.put('recovery-through',NOW.isoformat())
        portfolio = PortfolioStore(root/'portfolio.sqlite3')
        runner = AlpacaPortfolioRunner(supervisor.adapter,portfolio,clock=lambda:NOW,order_not_found=OrderNotFound)
        plan = runner.executor.create(account_id='synthetic',strategy_id='V69_CAUSAL',strategy_version='1',
            trading_session='synthetic-session',weights={},owned_symbols={'AAPL'},now=NOW)
        portfolio.record_metadata('portfolio-initial-capital:synthetic',D(1000))
        with portfolio.transaction():
            for row in broker.rows:
                intent = intent_from_order(row)
                snapshot = OrderSnapshot(intent,status=OrderStatus.FILLED,exchange_order_id=row['id'],
                    cumulative_filled_quantity=D('.1'))
                event = OrderEvent(intent.client_order_id,row['id'],OrderStatus.FILLED,D('.1'),D(100),
                    datetime.fromisoformat(row['filled_at']),'synthetic','fill-'+intent.client_order_id,
                    cumulative_filled_notional=D(10))
                record = OrderRecord(snapshot,NOW,D(100),OrderStatus.FILLED)
                payload = dict(record=record,reference_price=D(100),reservation_price=D(100),attempted=True,
                    uncertain=False,filled_notional=D(10))
                portfolio.db.execute('INSERT INTO portfolio_orders VALUES (?,?,?,?)',
                    (intent.client_order_id,plan,dumps(payload),0))
                portfolio.db.execute('INSERT INTO portfolio_confirmations VALUES (?,?,?)',
                    ('synthetic',event.event_id,dumps(event)))
        portfolio.capital_policy.configure(account_id='synthetic',currency='USD',budget=D(1000),fee_rate=D(0))
        runner.executor.allocate(account_id='synthetic',strategy_id='V69_CAUSAL',allocation_id='synthetic-funded',
                                 capital=D(1000),initial_cash=D(1000),official_equity=D(1000))
        portfolio.capital_policy.bind(account_id='synthetic',strategy_id='V69_CAUSAL',
                                      instance_id='synthetic-instance',allocation_id='synthetic-funded')
        def financial_paths():
            runner.executor.reconcile('synthetic')
            report = runner.report(plan)
            assert report.realized_pnl == 0 and report.traded_notional == D(n)*10
            assert not any(p.owned_quantity or p.owned_cost_basis for p in report.positions)
            capital = runner.executor.capital.snapshot('synthetic')
            assert capital.pool_cash == capital.unallocated == 0
            assert capital.strategies[0].cash == D(1000)
            risk = portfolio.capital_policy.risk_snapshot(runner.executor,'synthetic',official_equity=D(1000))
            assert risk.budget == D(1000)
        financial_paths()
        def poll():
            supervisor.poll()
            assert supervisor.health['account_recovered'] and supervisor.health['error'] is None
            assert supervisor.store.db.execute('SELECT count(*) FROM daily_reports').fetchone()[0] == 1
        poll()
        measure('supervisor_observer_full_poll',n,broker,poll,5)
        from factorlab.integrations.alpaca.cloud_execution import WeeklyExecution
        historical_plan = portfolio.plan(plan)
        historical_plan['phase'] = 'COMPLETE'
        portfolio.save_plan(historical_plan)
        supervisor.execution = WeeklyExecution(root,supervisor.adapter,clock=lambda:NOW,runner=runner)
        poll()
        measure('supervisor_execution_full_poll_closed_weekly_plan',n,broker,poll,5)
        measure('shared_reconcile_capital_risk_compact_lifecycle',n,broker,financial_paths,5)
        full = runner.report(plan,full_history=True)
        assert full.realized_pnl == 0 and full.traded_notional == D(n)*10
        def dr():
            evidence = recover_paper(root,PaperHTTP(AlpacaConfig('offline','offline'),transport=broker),since=START-timedelta(days=1))
            assert evidence['reconciled'], evidence
            assert evidence['cash_residual'] == '0'
            assert evidence['budget']['filled_notional'] == D(n)*10
            assert evidence['fill_count'] == n
            report = runner.report(plan)
            assert report.realized_pnl == 0 and report.traded_notional == D(n)*10
        measure('full_recover_paper',n,broker,dr,2)
        portfolio.close(); supervisor.adapter.close(); supervisor.store.db.close()
