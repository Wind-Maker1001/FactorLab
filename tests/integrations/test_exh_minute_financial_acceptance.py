"""Opt-in full-day EXH financial replay through the package worker and instance host."""
from dataclasses import asdict, replace
from decimal import Decimal as D
import json
import os
from pathlib import Path
import time
from types import SimpleNamespace as NS
from urllib.parse import parse_qs, urlparse

import pandas as pd
import psutil
import pytest

from factorlab.integrations.alpaca.adapter import OrderNotFound
from factorlab.integrations.alpaca.market_data.cache import MarketCache
from factorlab.integrations.alpaca.market_data.client import Credentials, MarketDataClient, Response
from factorlab.integrations.alpaca.market_data.service import MarketDataService
from factorlab.integrations.alpaca.market_data.sessions import AlpacaSessionCalendar
from factorlab.integrations.alpaca.strategy_instances import StrategyInstances
from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.package import build_package, install_package
from factorlab.trading.contracts import AccountSnapshot, AssetBalance, Market, OrderStatus, Position, Side
from factorlab.trading.storage import decode, dumps

PHASES = ['OVERNIGHT', 'PRE_MARKET', 'REGULAR', 'POST_MARKET']
SYMBOLS = ['SPY', 'QQQ']
STRATEGY = '''from decimal import Decimal
from factorlab.strategies.protocol import StrategySpecV2, DecisionV2
class Acceptance:
    def __init__(self, account_id):
        self.account_id = account_id
    def describe(self):
        phases = ['OVERNIGHT', 'PRE_MARKET', 'REGULAR', 'POST_MARKET']
        return StrategySpecV2(strategy_id='exh-minute-acceptance', version='1',
            market='ALPACA_US_EQUITY', account_id=self.account_id, symbols=['SPY', 'QQQ'],
            decision_kind='target_weights',
            data=dict(data_types=['closed_bar'], history_limit=1, historical_observations=False,
                phase_feeds={p: 'boats' if p == 'OVERNIGHT' else 'iex' for p in phases},
                phase_history_feeds={p: 'boats' if p == 'OVERNIGHT' else 'iex' for p in phases}),
            schedule=dict(kind='interval', interval_seconds=60,
                phase_policy=dict(version='EXH_V1', decision_phases=phases)),
            state=dict(version='1', migration='preserve', from_versions=[]),
            capital=dict(currency='USD', requested=Decimal('10000')),
            execution=dict(order_types=['LIMIT'], time_in_force=['DAY'], shorting=False,
                fractional_quantities=False, reduce_only=False, extended_hours=True,
                fill_phase_policy=dict(version='EXH_V1', allowed_phases=phases)))
    def decide(self, event, state):
        # A bounded rebalance each hour, with nonzero targets on every minute.
        n = state.get('events', 0)
        weight = Decimal('.2') if (n // 60) % 2 == 0 else Decimal('.3')
        return DecisionV2('target_weights', targets={'SPY': weight, 'QQQ': weight},
            state={'events': n + 1})
'''


class FullRefreshCache(MarketCache):
    """Baseline differs only in acquisition scope; publication remains durable."""
    def update_minutes(self, series, fetch, *, start, end, trading_date,
                       calendar_version, captured_at, **_):
        return super().update_minutes(series, fetch, start=start, end=end,
            trading_date=trading_date, calendar_version=calendar_version,
            captured_at=captured_at, revision_minutes=1440)


class Replay:
    def __init__(self, calendar, begin):
        self.calendar, self.begin, self.at = calendar, begin, begin
        self.requests = self.rows = self.bytes = 0
        self.quote_seconds = 0.0

    def clock(self):
        return self.at.to_pydatetime()

    def price(self, symbol):
        # Stationary marks isolate cache causality from mark-to-market drift.
        return D(100 if symbol == 'SPY' else 200)

    def request(self, url, headers, timeout):
        query = parse_qs(urlparse(url).query)
        if '/bars' in url:
            start, end = pd.Timestamp(query['start'][0]).tz_convert('UTC'), pd.Timestamp(query['end'][0]).tz_convert('UTC')
            feed = query['feed'][0]
            bars = {}
            for symbol in query['symbols'][0].split(','):
                rows = []
                for stamp in pd.date_range(start.ceil('min'), min(end, self.at).floor('min'), freq='min'):
                    window = self.calendar.phase_at(stamp)
                    if window.phase not in PHASES or stamp + pd.Timedelta(minutes=1) > self.at:
                        continue
                    if feed != ('boats' if window.phase == 'OVERNIGHT' else 'iex'):
                        continue
                    p = float(self.price(symbol))
                    rows.append(dict(t=stamp.isoformat(), o=p, h=p, l=p, c=p, v=100))
                bars[symbol] = rows
                self.rows += len(rows)
            body = dict(bars=bars, next_page_token=None)
        elif '/quotes/latest' in url:
            self.at += pd.Timedelta(milliseconds=100)
            body = {'quotes': {symbol: dict(t=self.at.isoformat(), bp=float(self.price(symbol)),
                ap=float(self.price(symbol))) for symbol in query['symbols'][0].split(',')}}
        else:
            raise AssertionError(url)
        self.requests += 1
        self.bytes += len(json.dumps(body, separators=(',', ':')).encode())
        return Response(200, {}, body)


class Broker:
    """Deterministic official-boundary fixture; production host owns all accounting."""
    def __init__(self, replay):
        self.replay = replay
        self.cash = D(10000)
        self.positions, self.orders, self.details, self.activities = {}, {}, {}, {}
        self.posts = []
        self.store = NS(order=self.orders.get, get=lambda _: None)
        self.http = NS(request=lambda *_, **__: [])
        self.read_corporate_activities = lambda **_: []
        self.submitted_seconds = []

    def read_asset(self, symbol):
        return dict(id='asset-' + symbol, symbol=symbol, **{'class': 'us_equity'},
            status='active', tradable=True, fractionable=False, marginable=True,
            overnight_tradable=True, attributes=['overnight_tradable'])

    def read_account(self):
        positions = tuple(Position(s, q, self.replay.price(s), self.replay.price(s), 'USD')
            for s, q in self.positions.items() if q)
        equity = self.cash + sum((p.quantity * self.replay.price(p.instrument_id) for p in positions), D(0))
        return AccountSnapshot(Market.ALPACA_US_EQUITY, 'paper', (AssetBalance('USD', self.cash),),
            positions, (), self.replay.clock(), True, official_equity=equity,
            official_cash=self.cash, official_available=self.cash, buying_power=self.cash,
            regt_buying_power=self.cash, initial_margin=D(0), maintenance_margin=D(0))

    def recover(self, *, with_orders=False):
        account = self.read_account()
        if with_orders:
            return account, lambda identity: (self.read_order_details(identity), self.read_order_executions(identity))
        return account

    def read_account_details(self):
        return NS(account_id='paper', equity=D(10000), cash=self.cash, buying_power=self.cash,
            regt_buying_power=self.cash, status='ACTIVE', shorting_enabled=False, multiplier=D(1),
            trading_blocked=False, account_blocked=False, trade_suspended_by_user=False)

    def read_corporate_activities(self, **_):
        return []

    def submit_order(self, intent, *, reservation_price, risk_admission=None):
        if risk_admission is not None:
            risk_admission(self.read_account())
        assert intent.extended_hours and intent.time_in_force == 'DAY'
        assert intent.client_order_id not in self.orders
        self.orders[intent.client_order_id] = intent
        self.posts.append(intent)
        signed = intent.quantity if intent.side == Side.BUY else -intent.quantity
        self.cash -= signed * intent.limit_price
        self.positions[intent.instrument_id] = self.positions.get(intent.instrument_id, D(0)) + signed
        self.details[intent.client_order_id] = dict(client_order_id=intent.client_order_id,
            exchange_order_id='official-' + intent.client_order_id, status=OrderStatus.FILLED,
            filled_quantity=intent.quantity, filled_avg_price=intent.limit_price,
            cumulative_filled_notional=intent.quantity * intent.limit_price, observed_at=self.replay.clock())
        self.activities[intent.client_order_id] = [dict(id='fill-' + intent.client_order_id,
            order_id='official-' + intent.client_order_id, qty=str(intent.quantity),
            price=str(intent.limit_price), symbol=intent.instrument_id,
            side=intent.side.value.lower(), transaction_time=self.replay.at.isoformat())]

    def read_order_details(self, identity):
        if identity not in self.details:
            raise OrderNotFound(identity)
        return self.details[identity]

    def read_order_executions(self, identity):
        return self.activities[identity]


def package(root):
    source = root / 'source'
    source.mkdir()
    (source / 'strategy.py').write_text(STRATEGY)
    namespace = {}
    exec(STRATEGY, namespace)
    spec = namespace['Acceptance']('paper').describe()
    declaration = asdict(spec)
    requirements = {k: declaration[k] for k in ('data', 'schedule', 'state', 'capital', 'execution')}
    requirements['capital']['requested'] = '10000'
    manifest = build_package(source, dict(schema_version=2, interface='FACTORLAB_DECISION_V2',
        strategy_id=spec.strategy_id, strategy_version='1', market=spec.market, account_id='paper',
        symbols=spec.symbols, execution_mode='target_weights', requirements=requirements,
        code_commit='a' * 40, entrypoint='strategy:Acceptance', files={'strategy.py': ''},
        configuration={'account_id': 'paper'}, dependencies=[], evidence={'offline': True},
        migration='wait_flat', calendar_timezone='America/New_York'), root / 'acceptance.zip')
    install_package(root / 'acceptance.zip', root / 'releases')
    return manifest


def percentiles(values):
    series = pd.Series(values)
    return dict(p50=float(series.quantile(.5)), p95=float(series.quantile(.95)), max=float(series.max()))


def run_group(root, releases, manifest, mode, minutes):
    root.mkdir()
    calendar = AlpacaSessionCalendar([dict(date='2026-12-04', open='09:30', close='16:00'),
        dict(date='2026-12-07', open='09:30', close='16:00')],
        coverage_start='2026-12-04', coverage_end='2026-12-07')
    begin, finish = calendar.day_bounds(pd.Timestamp('2026-12-07'))
    begin, finish = begin.tz_convert('UTC'), finish.tz_convert('UTC')
    replay = Replay(calendar, begin)
    broker = Broker(replay)
    binding = dict(market='ALPACA_US_EQUITY', account_id='paper',
        strategy_id='exh-minute-acceptance', instance_id='acceptance', allocation_id='acceptance-usd')
    deployments = DeploymentStore(root / 'deployments.sqlite3')
    deployments.register_instance(binding)
    view = deployments.for_instance('acceptance')
    view.request(manifest, dict(schema='FACTORLAB_CHAMPION_PROMOTION_V2', binding=binding,
        selection_id='offline', decision='PROMOTE', qualified=True, strictly_better=True,
        expected_active=None, package_id=manifest['package_id'], evidence=manifest['evidence']))
    view.close()
    deployments.close()
    configuration = dict(releases=str(releases), trusted_python=True,
        capital_policy=dict(currency='USD', budget='10000', fee_rate='0'),
        instances=[dict(binding=binding, funding=dict(capital='10000', initial_cash='10000'))])
    clients = {feed: MarketDataClient(Credentials('offline', 'offline'), feed=feed,
        request=replay.request, now=replay.clock) for feed in ('iex', 'boats')}
    service = MarketDataService(clients['iex'], MarketCache(root / 'history'), calendar)

    def start_host():
        host = StrategyInstances(root, broker, configuration, clock=replay.clock)
        if mode == 'full':
            host.cache = FullRefreshCache(root / 'history')
        return host

    host = start_host()
    latencies, rows = [], []
    process = psutil.Process()
    peak_rss = process.memory_info().rss
    cpu, wall = time.process_time(), time.perf_counter()
    restarts = 0
    try:
        for minute in range(1, minutes + 1):
            replay.at = begin + pd.Timedelta(minutes=minute, milliseconds=10)
            # The terminal boundary is expiry/replay, not a new order after DAY expiry.
            if replay.at >= finish:
                replay.at = finish - pd.Timedelta(milliseconds=1)
            if minute in (240, 480, 810, 1200):
                host.close()
                host = start_host()
                restarts += 1
            demand, feed, history = host.market_demand(calendar, replay.clock(), default_feed='iex')
            service.client = clients[feed]
            service.history_client = clients[history]
            before = (replay.requests, replay.rows, replay.bytes, len(broker.posts))
            started = time.perf_counter()
            host.tick(service, {}, replay.clock(), broker.read_account_details())
            # The production owner advances execution between minute decisions.
            # Exercise those same ticks until the immediate-fill model settles.
            for _ in range(8):
                if all(plan['phase'] in {'COMPLETE', 'ABANDONED'}
                       for plan in host.instances['acceptance'].plans()):
                    break
                host.tick(service, {}, replay.clock(), broker.read_account_details())
            assert all(plan['phase'] in {'COMPLETE', 'ABANDONED'}
                       for plan in host.instances['acceptance'].plans())
            elapsed = time.perf_counter() - started
            latencies.append(elapsed)
            state = host.state['instances']['acceptance']
            if state['state'] != 'RUNNING':
                from factorlab.integrations.alpaca.scheduling import schedule_window
                instance = host.instances['acceptance']
                routed = host._instance_service(instance, service, replay.clock())
                instance.event(routed, schedule_window(calendar, instance.spec.schedule, replay.clock()), broker.read_account())
            assert state['state'] == 'RUNNING', (minute, state)
            rss = process.memory_info().rss + sum(child.memory_info().rss for child in process.children() if child.is_running())
            peak_rss = max(peak_rss, rss)
            rows.append(dict(minute=minute, phase=calendar.phase_at(replay.clock()).phase,
                seconds=elapsed, requests=replay.requests-before[0], rows=replay.rows-before[1],
                bytes=replay.bytes-before[2], orders=len(broker.posts)-before[3], rss=rss,
                sqlite_bytes=sum(p.stat().st_size for p in root.glob('*.sqlite3*')),
                cache_bytes=sum(p.stat().st_size for p in (root/'history').rglob('*') if p.is_file()),
                worker_receipt=host.loaded[manifest['package_id']].last_worker_receipt,
                host_io=process.io_counters()._asdict()))
        events = sorted((root/'events').glob('*.json'))
        frozen_events = sorted((decode(json.loads(p.read_text())) for p in events), key=lambda e: e['event_id'])
        financial = dict(events=frozen_events, orders=[asdict(i) for i in broker.posts],
            details=broker.details, executions=broker.activities,
            cash=host.store.cash('paper', 'acceptance'), holdings=host.store.holdings('paper', 'acceptance'),
            account=asdict(broker.read_account()), checkpoint=host.views['acceptance'].checkpoint(),
            plans=[host.store.plan(p[0]) for p in host.store.db.execute('SELECT id FROM portfolio_plans ORDER BY rowid')])
        assert broker.posts and all(i.extended_hours for i in broker.posts)
        assert financial['holdings'] and financial['cash'] < D(10000)
        assert financial['checkpoint']['events'] >= minutes - 1
        report = dict(mode=mode, minutes=minutes, restarts=restarts, requests=replay.requests,
            response_rows=replay.rows, serialized_response_bytes=replay.bytes,
            cpu_seconds=time.process_time()-cpu, wall_seconds=time.perf_counter()-wall,
            peak_sampled_tree_rss=peak_rss, tick_seconds=percentiles(latencies), samples=rows,
            scope='offline in-process market transport and deterministic broker; real one-shot strategy Worker and instance host')
        return dumps(financial), report
    finally:
        host.close()


@pytest.mark.skipif(os.environ.get('EXH_FINANCIAL_ACCEPTANCE') != '1', reason='explicit full-day acceptance run')
def test_full_day_minute_financial_differential(tmp_path):
    manifest = package(tmp_path)
    minutes = int(os.environ.get('EXH_ACCEPTANCE_MINUTES', '1440'))
    full, a = run_group(tmp_path/'full', tmp_path/'releases', manifest, 'full', minutes)
    incremental, b = run_group(tmp_path/'incremental', tmp_path/'releases', manifest, 'incremental', minutes)
    assert full == incremental
    destination = Path(os.environ.get('EXH_FINANCIAL_REPORT', str(tmp_path/'financial-evidence.json')))
    destination.write_text(json.dumps(dict(full=a, incremental=b, financially_equal=True), indent=2))
