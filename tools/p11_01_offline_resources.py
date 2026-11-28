"""Measure a deterministic offline signed execution workload, without broker traffic."""
import ctypes
import json
import os
from pathlib import Path
import platform
import sys
import tempfile
import time


def memory():
    if os.name != 'nt':
        import resource
        return {'peak_rss_bytes': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024}
    from ctypes import wintypes
    class Counters(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in ('PeakWorkingSetSize', 'WorkingSetSize',
                'QuotaPeakPagedPoolUsage', 'QuotaPagedPoolUsage', 'QuotaPeakNonPagedPoolUsage',
                'QuotaNonPagedPoolUsage', 'PagefileUsage', 'PeakPagefileUsage')]
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi = ctypes.WinDLL('psapi', use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return {'rss_bytes': counters.WorkingSetSize, 'peak_rss_bytes': counters.PeakWorkingSetSize}


def main():
    started, cpu = time.perf_counter(), time.process_time()
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / 'src'))
    from datetime import datetime, timezone
    from decimal import Decimal as D
    from factorlab.trading.contracts import (AccountSnapshot, AssetBalance, Market,
        OrderEvent, OrderStatus, Position, Side)
    from factorlab.trading.portfolio_execution import (PortfolioExecutor, PortfolioStore,
        ExecutionQuote, InstrumentRules, OrderAbsent)
    from factorlab.trading.portfolio_risk import EquityMarginPolicy, PortfolioRiskLimits
    now = datetime(2026, 11, 24, 15, tzinfo=timezone.utc)

    class OfflineBroker:
        def __init__(self):
            self.cash, self.positions, self.events, self.posts = D(10000), {}, {}, []

        def read_account(self):
            return AccountSnapshot(Market.ALPACA_US_EQUITY, 'offline',
                (AssetBalance('USD', self.cash),), tuple(Position(s, q, D(10), D(10), 'USD')
                    for s, q in self.positions.items() if q), (), now, True,
                official_equity=D(10000), official_cash=self.cash, official_available=self.cash,
                initial_margin=D(0), maintenance_margin=D(0), cumulative_external_cash_flow=D(0),
                buying_power=D(20000), regt_buying_power=D(20000), margin_multiplier=D(2),
                shorting_enabled=True)

        def query_order(self, identity):
            if identity not in self.events:
                raise OrderAbsent(identity)
            return self.events[identity]

        def submit_order(self, intent):
            self.posts.append(intent)
            signed = intent.quantity if intent.side == Side.BUY else -intent.quantity
            self.positions[intent.instrument_id] = self.positions.get(intent.instrument_id, D(0)) + signed
            self.cash -= signed * intent.limit_price
            event = OrderEvent(intent.client_order_id, 'offline-' + intent.client_order_id,
                OrderStatus.FILLED, intent.quantity, intent.limit_price, now, 'offline-test-double',
                'fill-' + intent.client_order_id)
            self.events[intent.client_order_id] = event
            return event

    def setup_engine(directory):
        broker = OfflineBroker()
        store = PortfolioStore(directory / 'portfolio.sqlite3')
        executor = PortfolioExecutor(broker, store, quote_currency='USD', clock=lambda: now)
        store.capital_policy.configure(account_id='offline', currency='USD', budget=D(10000), fee_rate=D(0))
        executor.allocate(account_id='offline', strategy_id='alpha', allocation_id='alpha-usd',
            capital=D(1000), initial_cash=D(1000), official_equity=D(10000))
        store.capital_policy.bind(account_id='offline', strategy_id='alpha', instance_id='alpha',
            allocation_id='alpha-usd')
        executor.configure_portfolio_risk('offline', PortfolioRiskLimits(equity_margin={
            'alpha': EquityMarginPolicy(D(2000), D(1500), D(1500), D('.5'), D('1.5'),
                D('.3'), D('.3'), allow_short=True, max_buying_power=D(2000))}))
        return broker, store, executor

    def decision(executor, targets, event):
        return executor.create(account_id='offline', strategy_id='alpha', strategy_version='1',
            trading_session='2026-11-24', weights=targets, owned_symbols=list(targets),
            now=now, rebalance_id=event)

    def run(executor, identity):
        return executor.run_once(identity, equity=D(10000), now=now,
            quotes={'SPY': ExecutionQuote('SPY', D(10), D(10), now, now, '2026-11-24', 'offline')},
            rules={'SPY': InstrumentRules(D(1), D(1), time_in_force='DAY', marginable=True,
                shortable=True, easy_to_borrow=True, maintenance_margin_requirement=D(30))})

    imported = memory()
    with tempfile.TemporaryDirectory(prefix='factorlab-p11-resources-') as directory:
        broker, store, executor = setup_engine(Path(directory))
        initialized = memory()
        try:
            for index in range(40):
                weight = D('.5') if index % 2 == 0 else D('-.5')
                identity = decision(executor, {'SPY': weight}, event=str(index))
                for _ in range(4):
                    result = run(executor, identity)
                    if result.phase == 'COMPLETE':
                        break
                if result.phase != 'COMPLETE':
                    raise RuntimeError(result)
                executor.report(identity, official_equity=D(10000))
            settled = memory()
            output = dict(environment=platform.platform(), python=platform.python_version(),
                workload='offline test double; 40 alternating signed targets with persisted reversal and report',
                startup_after_import=imported, initialized=initialized, completed=settled,
                elapsed_seconds=time.perf_counter() - started,
                cpu_seconds=time.process_time() - cpu, offline_order_posts=len(broker.posts),
                official_network_requests=0,
                sqlite_pages=store.db.execute('PRAGMA page_count').fetchone()[0],
                sqlite_page_bytes=store.db.execute('PRAGMA page_size').fetchone()[0])
        finally:
            store.close()
    print(json.dumps(output, indent=2))


if __name__ == '__main__':
    main()
