"""Offline HTTP Alpaca Paper end-to-end acceptance for native V179 & V182 + V69 coexistence.

Validates:
- Real content-addressed V2 StrategyPackage build, install, and sandboxed subprocess execution.
- Read-only ^SP500TR benchmark provider (local + offline HTTP Yahoo) & substitute rejection.
- Missing ^SP500TR blocks ONLY V179/V182 while V69 continues unaffected.
- Simultaneous V69 + V179 + V182 coexistence under #260 SHARED_SAME_DIRECTION capital policy.
- Actual account/sleeve equity sizing (including small $1,000 fractional-share account).
- Split/adjustment factor conversion from adjusted research units to raw broker shares.
- Process restart, pause/resume, and package upgrade without duplicate weekly rebalances.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pandas as pd
import pytest

from factorlab.integrations.alpaca.adapter import AlpacaAdapter
from factorlab.integrations.alpaca.benchmark_data import (
    ALPACA_BENCHMARK_CAPABILITY,
    LocalBenchmarkProvider,
    YahooSP500TRProvider,
    validate_benchmark_series_id,
)
from factorlab.integrations.alpaca.cloud_execution import PreparationIncomplete
from factorlab.integrations.alpaca.cloud_runtime import weekly_window
from factorlab.integrations.alpaca.http import AlpacaConfig, PaperHTTP
from factorlab.integrations.alpaca.market_data.cache import MarketCache
from factorlab.integrations.alpaca.market_data.client import Credentials, MarketDataClient, Response
from factorlab.integrations.alpaca.market_data.service import MarketDataService
from factorlab.integrations.alpaca.market_data.sessions import AlpacaSessionCalendar
from factorlab.integrations.alpaca.strategy_instances import StrategyInstances
from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.loader import LoadedStrategy
from factorlab.strategies.package import build_package, install_package, model_refresh_candidate
from factorlab.strategies.qlib_blend_ridge import (
    canonical_artifact_digest,
    dump_artifact_python_module,
    train_monthly_ridge_artifact,
)
from factorlab.strategies.v179_v182 import ASSETS, BENCHMARK_SERIES
from factorlab.strategies.v179_v182_runtime import (
    V179AlpacaStrategy,
    V182AlpacaStrategy,
    build_v179_package,
    build_v182_package,
)
from factorlab.trading.capital import CapitalPolicyMode
from factorlab.trading.control import RiskLimits
from factorlab.trading.portfolio_risk import PortfolioRiskLimits
from factorlab.trading.storage import decode

ROOT = Path(__file__).parents[1] / 'fixtures' / 'v179_v182_original'
ARTIFACT_PATH = Path(__file__).parents[2] / 'examples' / 'v179_v182_alpaca' / 'artifacts' / 'v179_v182_ridge_target.json'
BENCHMARK_PARQUET = ROOT / 'fixtures' / 'target' / 'benchmark.parquet'


@pytest.fixture(scope='module')
def frozen_market_history():
    mkt = ROOT / 'fixtures' / 'target'
    bars = {symbol: pd.read_parquet(mkt / f'{symbol}.parquet') for symbol in ASSETS}
    return bars, pd.read_parquet(BENCHMARK_PARQUET)


@pytest.fixture(scope='module')
def frozen_market_slice(frozen_market_history):
    """Use the last 320 sessions, including 252+ sessions before 2026-10-05."""
    history, benchmark = frozen_market_history
    bars = {symbol: frame.iloc[-320:].copy() for symbol, frame in history.items()}
    bench = benchmark.iloc[-320:].copy()
    artifact = json.loads(ARTIFACT_PATH.read_text(encoding='utf-8'))
    return bars, bench, artifact


class OfflineAlpacaPaperServer:
    """In-memory offline HTTP simulator for Alpaca Paper Trading + Market Data REST APIs."""

    def __init__(self, *, account_id: str, initial_cash: D, bars: dict[str, pd.DataFrame],
                 now_fn, factor_override: dict[str, float] | None = None):
        self.account_id = account_id
        self.cash = D(initial_cash)
        self.bars = bars
        self.now_fn = now_fn
        self.factor_override = dict(factor_override or {})
        self.positions: dict[str, dict] = {}
        self.orders_by_cid: dict[str, dict] = {}
        self.fill_activities: list[dict] = []
        self.order_seq = 0
        self.posts: list[dict] = []
        self.days = bars['AAPL'].index
        self.last_prices = {
            s: D(str(round(self._raw_bar_price(s, float(bars[s].loc[:'2026-10-02', 'close'].iloc[-1])), 2)))
            for s in ASSETS
        }

    def _raw_bar_price(self, symbol: str, adj_val: float) -> float:
        factor = self.factor_override.get(symbol, 1.0)
        return float(adj_val) / factor

    def _raw_bar_vol(self, symbol: str, adj_vol: float) -> float:
        factor = self.factor_override.get(symbol, 1.0)
        return float(adj_vol) * factor

    def _equity(self) -> D:
        mv = sum(
            D(p['qty']) * self.last_prices[s]
            for s, p in self.positions.items()
            if D(p['qty']) != 0
        )
        return self.cash + mv

    def paper_transport(self, method: str, path: str, params: dict | None, body: dict | None):
        params = dict(params or {})
        now_iso = self.now_fn().isoformat().replace('+00:00', 'Z')

        if method == 'GET' and path == '/v2/account':
            eq = self._equity()
            return 200, {
                'id': self.account_id,
                'status': 'ACTIVE',
                'currency': 'USD',
                'cash': str(self.cash),
                'equity': str(eq),
                'buying_power': str(self.cash),
                'non_marginable_buying_power': str(self.cash),
                'portfolio_value': str(eq),
                'multiplier': '1',
                'trading_blocked': False,
                'transfers_blocked': False,
                'account_blocked': False,
                'shorting_enabled': False,
                'pattern_day_trader': False,
            }
        if method == 'GET' and path == '/v2/positions':
            out = []
            for sym, pos in sorted(self.positions.items()):
                qty = D(pos['qty'])
                if qty == 0:
                    continue
                px = self.last_prices[sym]
                out.append({
                    'asset_id': 'official-' + sym,
                    'symbol': sym,
                    'qty': str(qty),
                    'avg_entry_price': pos['avg_entry_price'],
                    'current_price': str(px),
                    'market_value': str(qty * px),
                    'side': 'long',
                })
            return 200, out
        if method == 'GET' and path == '/v2/orders':
            status_filter = params.get('status', 'open')
            items = list(self.orders_by_cid.values())
            if status_filter == 'open':
                items = [o for o in items if o['status'] not in {'filled', 'canceled', 'rejected', 'expired'}]
            return 200, items
        if method == 'DELETE' and path.startswith('/v2/orders/'):
            oid = path.split('/')[-1]
            for order in self.orders_by_cid.values():
                if order['id'] == oid:
                    if order['status'] not in {'filled', 'canceled', 'rejected', 'expired'}:
                        order['status'] = 'canceled'
                    return 204, {}
            return 404, {'message': 'order not found'}
        if method == 'GET' and path == '/v2/orders:by_client_order_id':
            cid = params['client_order_id']
            order = self.orders_by_cid.get(cid)
            if order is None:
                return 404, {'message': 'order not found'}
            return 200, order
        if method == 'GET' and path.startswith('/v2/assets/'):
            sym = path.split('/')[-1]
            return 200, {
                'id': 'official-' + sym,
                'symbol': sym,
                'class': 'us_equity',
                'status': 'active',
                'tradable': True,
                'fractionable': True,
            }
        if method == 'GET' and path == '/v2/corporate_actions/announcements':
            return 200, []
        if method == 'GET' and path == '/v2/account/activities/FILL':
            return 200, list(self.fill_activities)
        if method == 'GET' and path.startswith('/v2/account/activities'):
            return 200, []
        if method == 'POST' and path == '/v2/orders':
            payload = dict(body or {})
            cid = payload['client_order_id']
            if cid in self.orders_by_cid:
                return 200, self.orders_by_cid[cid]
            self.order_seq += 1
            sym = payload['symbol']
            side = payload['side']
            qty = D(str(payload['qty']))
            fill_px = self.last_prices[sym]
            notional = qty * fill_px
            if side == 'buy':
                if notional > self.cash + D('0.01'):
                    return 403, {'message': 'insufficient buying power'}
                self.cash -= notional
                prev_qty = D(self.positions.get(sym, {}).get('qty', '0'))
                prev_cost = prev_qty * D(self.positions.get(sym, {}).get('avg_entry_price', str(fill_px)))
                new_qty = prev_qty + qty
                avg_px = (prev_cost + notional) / new_qty if new_qty > 0 else fill_px
                self.positions[sym] = {'qty': str(new_qty), 'avg_entry_price': str(avg_px)}
            else:
                prev_qty = D(self.positions.get(sym, {}).get('qty', '0'))
                if qty > prev_qty + D('1e-9'):
                    return 403, {'message': 'insufficient qty'}
                self.cash += notional
                new_qty = max(D(0), prev_qty - qty)
                if new_qty == 0:
                    self.positions.pop(sym, None)
                else:
                    self.positions[sym]['qty'] = str(new_qty)
            order = {
                'id': f'alpaca-ord-{self.order_seq}',
                'client_order_id': cid,
                'symbol': sym,
                'side': side,
                'type': payload['type'],
                'time_in_force': payload['time_in_force'],
                'qty': str(qty),
                'filled_qty': str(qty),
                'filled_avg_price': str(fill_px),
                'limit_price': payload.get('limit_price'),
                'status': 'filled',
                'created_at': now_iso,
                'submitted_at': now_iso,
                'updated_at': now_iso,
                'filled_at': now_iso,
            }
            self.orders_by_cid[cid] = order
            self.fill_activities.append({
                'id': f'fill-{self.order_seq}',
                'activity_type': 'FILL',
                'order_id': order['id'],
                'symbol': sym,
                'side': side,
                'qty': str(qty),
                'price': str(fill_px),
                'transaction_time': now_iso,
            })
            self.posts.append(order)
            return 200, order
        raise AssertionError(f'unexpected paper HTTP request: {method} {path} {params}')

    def market_transport(self, url: str, headers: dict, timeout: float):
        parsed = urlparse(url)
        path = parsed.path
        params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        if path == '/v2/calendar':
            rows = [
                {'date': str(day.date()), 'open': '09:30', 'close': '16:00'}
                for day in self.days
            ]
            return Response(200, {'X-Request-ID': 'cal'}, rows)
        if path == '/v2/clock':
            now_iso = self.now_fn().isoformat().replace('+00:00', 'Z')
            return Response(200, {'X-Request-ID': 'clk'}, {
                'timestamp': now_iso, 'is_open': True,
                'next_open': now_iso, 'next_close': now_iso,
            })
        if path == '/v2/stocks/bars':
            symbols = params['symbols'].split(',')
            adj = params.get('adjustment', 'raw')
            start_day = pd.Timestamp(params['start']).tz_convert('America/New_York').tz_localize(None).normalize()
            end_day = pd.Timestamp(params['end']).tz_convert('America/New_York').tz_localize(None).normalize()
            out = {}
            for sym in symbols:
                df = self.bars[sym]
                sub = df.loc[(df.index >= start_day) & (df.index <= end_day)]
                rows = []
                for day, r in sub.iterrows():
                    if adj == 'raw':
                        o = self._raw_bar_price(sym, r['open'])
                        h = self._raw_bar_price(sym, r['high'])
                        l = self._raw_bar_price(sym, r['low'])
                        c = self._raw_bar_price(sym, r['close'])
                        v = self._raw_bar_vol(sym, r['volume'])
                    else:
                        o, h, l, c, v = float(r['open']), float(r['high']), float(r['low']), float(r['close']), float(r['volume'])
                    h = max(h, o, l, c)
                    l = min(l, o, h, c)
                    rows.append({
                        't': pd.Timestamp(day).tz_localize('America/New_York').tz_convert('UTC').isoformat().replace('+00:00', 'Z'),
                        'o': o, 'h': h, 'l': l, 'c': c, 'v': v,
                    })
                out[sym] = rows
            return Response(200, {'X-Request-ID': 'bars'}, {'bars': out, 'next_page_token': None})
        if path == '/v2/stocks/quotes/latest':
            symbols = params['symbols'].split(',')
            quote_ts = (self.now_fn() + timedelta(milliseconds=5)).isoformat().replace('+00:00', 'Z')
            quotes = {}
            for sym in symbols:
                px = float(self.last_prices[sym])
                quotes[sym] = {'t': quote_ts, 'bp': px, 'ap': px}
            return Response(200, {'X-Request-ID': 'quotes'}, {'quotes': quotes})
        raise AssertionError(f'unexpected market HTTP request: {url}')


def _promote(view, manifest, selection_id):
    view.request(
        manifest,
        dict(
            schema='FACTORLAB_CHAMPION_PROMOTION_V2',
            binding=view.binding(),
            selection_id=selection_id,
            decision='PROMOTE',
            qualified=True,
            strictly_better=True,
            expected_active=view.snapshot()['active'],
            package_id=manifest['package_id'],
            evidence=manifest['evidence'],
        ),
    )


def test_alpaca_benchmark_capability_and_yahoo_offline_http(frozen_market_slice):
    bars, bench, _ = frozen_market_slice
    assert ALPACA_BENCHMARK_CAPABILITY['alpaca_stocks_api_supports_sp500tr'] is False
    for forbidden in ('SPY', 'QQQ', '^GSPC', 'SPX'):
        with pytest.raises(ValueError, match=r'\^SP500TR'):
            validate_benchmark_series_id(forbidden)

    days = bars['AAPL'].index
    cal = AlpacaSessionCalendar(
        [dict(date=str(d.date()), open='09:30', close='16:00') for d in days],
        coverage_start=str((days[0] - pd.Timedelta(days=7)).date()),
        coverage_end=str(days[-1].date()),
    )
    session = days[-1]
    prior_days = days[-253:-1]
    cutoff = cal.at(prior_days[-1], 'close').to_pydatetime()
    now = cal.at(session, 'open').to_pydatetime() + timedelta(minutes=5)

    timestamps = [int(cal.at(d, 'close').timestamp()) for d in prior_days]
    closes = [float(bench.at[d, 'close']) for d in prior_days]
    yahoo_payload = {'chart': {'result': [{'timestamp': timestamps, 'indicators': {'quote': [{'close': closes}]}}]}}
    provider = YahooSP500TRProvider(transport=lambda url, timeout: (200, yahoo_payload), clock=lambda: now)
    hist = provider.history(BENCHMARK_SERIES, calendar=cal, days=prior_days, signal_cutoff=cutoff, now=now)
    assert hist.series_id == BENCHMARK_SERIES
    assert hist.source == 'YAHOO:^SP500TR'
    assert len(hist.records) == 252
    assert hist.records[-1]['payload']['session'] == str(prior_days[-1].date())

    # HTTP failure raises PreparationIncomplete (fail-closed, never falls back to SPY/QQQ).
    failing = YahooSP500TRProvider(transport=lambda url, timeout: (503, {}), clock=lambda: now)
    with pytest.raises(PreparationIncomplete, match='BENCHMARK_HTTP_ERROR'):
        failing.history(BENCHMARK_SERIES, calendar=cal, days=prior_days, signal_cutoff=cutoff, now=now)


def test_v179_v182_packages_coexist_with_v69_isolated_state_restart_upgrade_and_missing_benchmark(
    tmp_path, frozen_market_slice, monkeypatch
):
    bars, bench, artifact = frozen_market_slice
    # Execution session: Monday 2026-10-05 (active positive AAPL, TQQQ, QQQ weights for V69/V179/V182).
    now_box = [datetime(2026, 10, 5, 13, 35, 0, tzinfo=timezone.utc)]

    def clock():
        return now_box[0]

    def tick_clock():
        now_box[0] = now_box[0] + timedelta(milliseconds=10)
        return now_box[0]

    class AccountClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock().astimezone(tz)

    monkeypatch.setattr('factorlab.integrations.alpaca.models.datetime', AccountClock)

    # Use non-trivial corporate-action adjustment factor (0.5 on AAPL) to validate raw share conversion.
    server = OfflineAlpacaPaperServer(
        account_id='paper-p10-03',
        initial_cash=D('40000'),
        bars=bars,
        now_fn=clock,
        factor_override={'AAPL': 0.5},
    )
    adapter = AlpacaAdapter(
        PaperHTTP(AlpacaConfig('key', 'secret', 'https://paper-api.alpaca.markets'), transport=server.paper_transport),
        tmp_path / 'account.sqlite3',
        limits=RiskLimits(D('50000'), D('50000'), D('50000'), 100),
    )
    client = MarketDataClient(Credentials('key', 'secret'), feed='iex', request=server.market_transport, now=tick_clock)
    service = MarketDataService.connect(client, MarketCache(tmp_path / 'history'), start='2025-08-01', end='2026-11-23')

    # Build real V2 StrategyPackages for V179 and V182 (bundling frozen model_artifact.py).
    releases = tmp_path / 'releases'
    pkg_v179 = build_v179_package(
        account_id='paper-p10-03',
        capital='10000',
        model_artifact=artifact,
        code_commit='1' * 40,
        destination=tmp_path / 'v179-v1.zip',
        evidence={'p10_03': 'v179', 'champion_promoted': False},
        feed='iex',
    )
    pkg_v182 = build_v182_package(
        account_id='paper-p10-03',
        capital='5000',
        model_artifact=artifact,
        code_commit='2' * 40,
        destination=tmp_path / 'v182-v1.zip',
        evidence={'p10_03': 'v182', 'champion_promoted': False},
        feed='iex',
    )
    rel_179, _ = install_package(tmp_path / 'v179-v1.zip', releases)
    rel_182, _ = install_package(tmp_path / 'v182-v1.zip', releases)

    # Verify both packages load cleanly in the isolated sandboxed subprocess worker (no sklearn!).
    loaded_179 = LoadedStrategy.from_strategy_package(rel_179, trusted=True)
    loaded_182 = LoadedStrategy.from_strategy_package(rel_182, trusted=True)
    assert loaded_179.spec.strategy_id == 'V179_TREND_BLEND'
    assert loaded_182.spec.strategy_id == 'V182_RECOVERY_BLEND'
    assert loaded_179.spec.symbols == list(ASSETS)
    assert BENCHMARK_SERIES not in loaded_179.spec.symbols

    b_v69 = dict(market='ALPACA_US_EQUITY', account_id='paper-p10-03', strategy_id='V69_CAUSAL',
                 instance_id='V69_CAUSAL', allocation_id='v69-original')
    b_v179 = dict(market='ALPACA_US_EQUITY', account_id='paper-p10-03', strategy_id='V179_TREND_BLEND',
                  instance_id='V179_TREND', allocation_id='v179-usd')
    b_v182 = dict(market='ALPACA_US_EQUITY', account_id='paper-p10-03', strategy_id='V182_RECOVERY_BLEND',
                  instance_id='V182_RECOVERY', allocation_id='v182-usd')

    # Pre-register V179 and V182 package activations (V69 keeps its native adoption path untouched).
    dep_store = DeploymentStore(tmp_path / 'deployments.sqlite3')
    for binding, manifest, sel in ((b_v179, pkg_v179, 'init-v179'), (b_v182, pkg_v182, 'init-v182')):
        dep_store.register_instance(binding)
        view = dep_store.for_instance(binding['instance_id'])
        _promote(view, manifest, sel)
        view.close()
    dep_store.close()

    configuration = dict(
        releases=str(releases),
        trusted_python=True,
        capital_policy=dict(
            currency='USD',
            budget='35000',
            fee_rate='0',
            mode=CapitalPolicyMode.SHARED_SAME_DIRECTION.value,
        ),
        instances=[
            dict(binding=b_v69, native_v69=True, funding={'capital': '20000', 'initial_cash': '20000'}),
            dict(binding=b_v179, funding={'capital': '10000', 'initial_cash': '10000'}),
            dict(binding=b_v182, funding={'capital': '5000', 'initial_cash': '5000'}),
        ],
    )

    win = weekly_window(service.calendar, clock())
    facts = adapter.read_account_details()

    # Phase 1: Missing ^SP500TR benchmark blocks ONLY V179 and V182, while V69 ticks to WEEK_COMPLETE!
    host_missing = StrategyInstances(
        tmp_path, adapter, configuration, clock=tick_clock, revision='a' * 40, benchmark_provider=None
    )
    host_missing.runner.executor.configure_portfolio_risk(
        'paper-p10-03', PortfolioRiskLimits(max_gross_exposure=D('100000')))
    for _ in range(6):
        host_missing.tick(service, win, clock(), adapter.read_account_details())
        if host_missing.state['instances']['V69_CAUSAL']['state'] == 'WEEK_COMPLETE':
            break
    assert host_missing.state['instances']['V69_CAUSAL']['state'] == 'WEEK_COMPLETE', host_missing.native['V69_CAUSAL'].execution
    assert host_missing.state['instances']['V179_TREND']['state'] == 'PREPARATION_INCOMPLETE'
    assert 'MISSING_BENCHMARK_PROVIDER:^SP500TR' in host_missing.state['instances']['V179_TREND']['reason']
    assert host_missing.state['instances']['V182_RECOVERY']['state'] == 'PREPARATION_INCOMPLETE'
    assert 'MISSING_BENCHMARK_PROVIDER:^SP500TR' in host_missing.state['instances']['V182_RECOVERY']['reason']
    v69_posts = len(server.posts)
    assert v69_posts == 4
    host_missing.close()

    # Phase 2: Supply verified read-only ^SP500TR snapshot with advancing clock -> V179 & V182 execute cleanly alongside V69!
    bench_provider = LocalBenchmarkProvider(BENCHMARK_PARQUET, clock=tick_clock)
    host = StrategyInstances(
        tmp_path, adapter, configuration, clock=tick_clock, revision='a' * 40, benchmark_provider=bench_provider
    )
    for _ in range(6):
        host.tick(service, win, clock(), adapter.read_account_details())
        if all(
            host.state['instances'][name]['state'] in {'RUNNING', 'WEEK_COMPLETE'}
            for name in ('V69_CAUSAL', 'V179_TREND', 'V182_RECOVERY')
        ) and all(
            host.store.plan(host.report()[name]['task'])['phase'] == 'COMPLETE'
            for name in ('V179_TREND', 'V182_RECOVERY')
            if host.report()[name]['task'] is not None
        ):
            break
    assert host.state['instances']['V69_CAUSAL']['state'] == 'WEEK_COMPLETE'
    assert host.state['instances']['V179_TREND']['state'] == 'RUNNING'
    assert host.state['instances']['V182_RECOVERY']['state'] == 'RUNNING'
    assert host.state['state'] == 'RUNNING'

    reports = host.report()
    # Independent allocations, checkpoints, cash and positions per instance.
    assert reports['V69_CAUSAL']['binding']['allocation_id'] == 'v69-original'
    assert reports['V179_TREND']['binding']['allocation_id'] == 'v179-usd'
    assert reports['V182_RECOVERY']['binding']['allocation_id'] == 'v182-usd'
    assert host.views['V179_TREND'].checkpoint()['checkpoint']['last_week'] == [2026, 41]
    assert host.views['V182_RECOVERY'].checkpoint()['checkpoint']['last_week'] == [2026, 41]
    # Shared capital policy #260 owns all 8 symbols across all 3 instances in SHARED_SAME_DIRECTION mode.
    assert host.store.capital_policy.mode('paper-p10-03') == CapitalPolicyMode.SHARED_SAME_DIRECTION
    aapl_owners = {o.instance_id for o in host.store.capital_policy.ownership('paper-p10-03', 'AAPL')}
    assert aapl_owners == {'V69_CAUSAL', 'V179_TREND', 'V182_RECOVERY'}
    # Verify actual sleeve sizing: V179 ($10k) and V182 ($5k) stayed strictly within their allocations!
    assert reports['V179_TREND']['cash'] >= D(0) and reports['V179_TREND']['cash'] <= D('10000')
    assert reports['V182_RECOVERY']['cash'] >= D(0) and reports['V182_RECOVERY']['cash'] <= D('5000')
    posts_after_exec = len(server.posts)
    assert posts_after_exec > v69_posts  # V179 & V182 actually submitted real orders!
    # Verify TQQQ economic multiplier recorded on V179/V182 plans.
    plan_179 = host.store.plan(reports['V179_TREND']['task'])
    assert plan_179['request']['multipliers'] == {'TQQQ': D(3)}
    risk = host.runner.executor.portfolio_risk_snapshot('paper-p10-03')
    expected_gross = sum(
        D(position['qty']) * server.last_prices[symbol] * (3 if symbol == 'TQQQ' else 1)
        for symbol, position in server.positions.items())
    assert risk.valid, risk.missing
    assert risk.gross_exposure == expected_gross
    assert risk.symbol_exposure['TQQQ'] == D(server.positions['TQQQ']['qty']) * server.last_prices['TQQQ'] * 3
    assert sum(item.gross_exposure for item in risk.strategies.values()) == expected_gross
    assert set(risk.strategies) == {'V69_CAUSAL', 'V179_TREND', 'V182_RECOVERY'}

    # Phase 3: Repeated ticks & full process restart produce ZERO duplicate rebalances/orders.
    host.tick(service, win, clock(), adapter.read_account_details())
    assert len(server.posts) == posts_after_exec
    host.close()

    restarted = StrategyInstances(
        tmp_path, adapter, configuration, clock=tick_clock, revision='a' * 40, benchmark_provider=bench_provider
    )
    restarted.tick(service, win, clock(), adapter.read_account_details())
    assert len(server.posts) == posts_after_exec
    assert restarted.views['V179_TREND'].checkpoint()['checkpoint']['last_week'] == [2026, 41]
    assert restarted.views['V182_RECOVERY'].checkpoint()['checkpoint']['last_week'] == [2026, 41]

    # Phase 4: Pause / Resume on V179 does not affect V69/V182 and does not duplicate orders.
    restarted.store.capital_policy.pause('paper-p10-03', 'V179_TREND', True)
    assert restarted.store.capital_policy.snapshot('paper-p10-03', 'V179_TREND').paused is True
    restarted.store.capital_policy.pause('paper-p10-03', 'V179_TREND', False)
    restarted.tick(service, win, clock(), adapter.read_account_details())
    assert len(server.posts) == posts_after_exec

    # Phase 5: Package upgrade on V182 using explicit wait_flat still waits while holding positions
    # without duplicate orders or state corruption.
    pkg_v182_v2 = build_v182_package(
        account_id='paper-p10-03',
        capital='5000',
        model_artifact=artifact,
        code_commit='3' * 40,
        destination=tmp_path / 'v182-v2.zip',
        evidence={'p10_03': 'v182-v2', 'champion_promoted': False},
        feed='iex',
        migration='wait_flat',
    )
    install_package(tmp_path / 'v182-v2.zip', releases)
    _promote(restarted.views['V182_RECOVERY'], pkg_v182_v2, 'upgrade-v182')
    restarted.tick(service, win, clock(), adapter.read_account_details())
    assert restarted.views['V182_RECOVERY'].pending()['reason'] == 'WAIT_OLD_POSITIONS'
    assert len(server.posts) == posts_after_exec
    restarted.close()
    adapter.store.db.close()


def test_small_paper_account_fractional_shares_and_equity_scaling(tmp_path, frozen_market_slice):
    """Verify $1,000 small paper account produces legal fractional shares scaled to actual equity."""
    bars, _, artifact = frozen_market_slice
    now_box = [datetime(2026, 10, 5, 13, 35, 0, tzinfo=timezone.utc)]

    def clock():
        return now_box[0]

    def tick_clock():
        now_box[0] = now_box[0] + timedelta(milliseconds=10)
        return now_box[0]

    server = OfflineAlpacaPaperServer(
        account_id='paper-small', initial_cash=D('1000'), bars=bars, now_fn=clock
    )
    adapter = AlpacaAdapter(
        PaperHTTP(AlpacaConfig('key', 'secret', 'https://paper-api.alpaca.markets'), transport=server.paper_transport),
        tmp_path / 'account.sqlite3',
        limits=RiskLimits(D('50000'), D('50000'), D('50000'), 100),
    )
    client = MarketDataClient(Credentials('key', 'secret'), feed='iex', request=server.market_transport, now=tick_clock)
    service = MarketDataService.connect(client, MarketCache(tmp_path / 'history'), start='2025-08-01', end='2026-11-23')

    releases = tmp_path / 'releases'
    pkg = build_v179_package(
        account_id='paper-small', capital='1000', model_artifact=artifact,
        code_commit='4' * 40, destination=tmp_path / 'v179-small.zip',
        evidence={'small_account': True}, feed='iex',
    )
    install_package(tmp_path / 'v179-small.zip', releases)
    binding = dict(market='ALPACA_US_EQUITY', account_id='paper-small', strategy_id='V179_TREND_BLEND',
                   instance_id='V179_SMALL', allocation_id='v179-small-usd')
    dep = DeploymentStore(tmp_path / 'deployments.sqlite3')
    dep.register_instance(binding)
    v = dep.for_instance('V179_SMALL')
    _promote(v, pkg, 'small-init')
    v.close()
    dep.close()

    host = StrategyInstances(
        tmp_path, adapter,
        dict(releases=str(releases), trusted_python=True,
             instances=[dict(binding=binding, funding={'capital': '1000', 'initial_cash': '1000'})]),
        clock=tick_clock, revision='4' * 40,
        benchmark_provider=LocalBenchmarkProvider(BENCHMARK_PARQUET, clock=tick_clock),
    )
    host.tick(service, weekly_window(service.calendar, clock()), clock(), adapter.read_account_details())
    assert host.state['instances']['V179_SMALL']['state'] == 'RUNNING'
    assert len(server.posts) > 0
    # Total spent must be bounded by $1,000 (not $300,000!) and contain fractional shares.
    spent = D('1000') - host.store.cash('paper-small', 'V179_SMALL')
    assert D(0) < spent <= D('900.01')
    assert any(D(o['qty']) != D(o['qty']).to_integral_value() for o in server.posts)
    host.close()
    adapter.store.db.close()


def test_benchmark_advancing_clock_http_delay_explicit_received_at_pit_and_isolation(
    tmp_path, frozen_market_slice, monkeypatch
):
    """P1 regression: advancing clock, simulated HTTP delay, explicit received_at,
    future-data rejection, historical PIT replay, and V69 isolation under Yahoo failures.
    """
    from factorlab.integrations.alpaca.scheduling import schedule_window
    from factorlab.integrations.alpaca.strategy_assets import StrategyAssets
    from factorlab.integrations.alpaca.strategy_data import StrategyData
    from factorlab.trading.portfolio_execution import PortfolioStore

    bars, bench, artifact = frozen_market_slice
    days = bars['AAPL'].index
    cal = AlpacaSessionCalendar(
        [dict(date=str(d.date()), open='09:30', close='16:00') for d in days],
        coverage_start=str((days[0] - pd.Timedelta(days=7)).date()),
        coverage_end=str(days[-1].date()),
    )
    session = pd.Timestamp('2026-10-05')
    pos = days.get_loc(session)
    prior_days = days[pos - 252:pos]
    cutoff = cal.at(prior_days[-1], 'close').to_pydatetime()

    # Shared genuinely advancing clock (+500ms per call).
    clock_state = [datetime(2026, 10, 5, 13, 35, 0, tzinfo=timezone.utc)]

    def advancing_clock():
        clock_state[0] = clock_state[0] + timedelta(milliseconds=500)
        return clock_state[0]

    # 1. LocalBenchmarkProvider under real advancing clock (live mode: no pre-fetch now).
    start_ts = clock_state[0]
    local_live = LocalBenchmarkProvider(BENCHMARK_PARQUET, clock=advancing_clock)
    hist_local = local_live.history(
        BENCHMARK_SERIES,
        calendar=cal,
        days=prior_days,
        signal_cutoff=cutoff,
    )
    assert hist_local.acquired_at > start_ts
    assert hist_local.signal_cutoff == cutoff
    assert hist_local.knowledge_cutoff == hist_local.acquired_at
    assert len(hist_local.records) == 252
    assert all(r['observed_at'] == hist_local.acquired_at for r in hist_local.records)
    assert hist_local.records[-1]['effective_at'] == cutoff

    # 2. YahooSP500TRProvider under simulated HTTP delay (+1.5s inside transport) + extra future bar in payload.
    extra_days = days[pos - 252:pos + 2]  # includes execution session + future session after cutoff
    yahoo_payload = {
        'chart': {
            'result': [{
                'timestamp': [int(cal.at(d, 'close').timestamp()) for d in extra_days],
                'indicators': {'quote': [{'close': [float(bench.at[d, 'close']) for d in extra_days]}]},
            }]
        }
    }
    pre_http = clock_state[0]

    def delayed_transport(url: str, timeout: float):
        clock_state[0] = clock_state[0] + timedelta(milliseconds=1500)
        return 200, yahoo_payload

    yahoo_live = YahooSP500TRProvider(transport=delayed_transport, clock=advancing_clock)
    hist_yahoo = yahoo_live.history(
        BENCHMARK_SERIES,
        calendar=cal,
        days=prior_days,
        signal_cutoff=cutoff,
    )
    assert hist_yahoo.acquired_at >= pre_http + timedelta(milliseconds=1500)
    assert hist_yahoo.knowledge_cutoff == hist_yahoo.acquired_at
    assert len(hist_yahoo.records) == 252
    assert hist_yahoo.records[-1]['payload']['session'] == str(prior_days[-1].date())
    assert all(r['effective_at'] <= cutoff for r in hist_yahoo.records)

    # 3. Full StrategyData.event() with advancing clock + both LocalBenchmarkProvider and delayed Yahoo provider.
    server = OfflineAlpacaPaperServer(
        account_id='paper-p1-clock',
        initial_cash=D('40000'),
        bars=bars,
        now_fn=lambda: clock_state[0],
    )
    adapter = AlpacaAdapter(
        PaperHTTP(AlpacaConfig('key', 'secret', 'https://paper-api.alpaca.markets'), transport=server.paper_transport),
        tmp_path / 'p1-account.sqlite3',
        limits=RiskLimits(D('50000'), D('50000'), D('50000'), 100),
    )
    client = MarketDataClient(
        Credentials('key', 'secret'), feed='iex', request=server.market_transport, now=advancing_clock
    )
    service = MarketDataService.connect(client, MarketCache(tmp_path / 'p1-cache'), start='2025-08-01', end='2026-11-23')
    store = PortfolioStore(tmp_path / 'p1-portfolio.sqlite3')
    assets = StrategyAssets(adapter, store, clock=advancing_clock)
    spec = V179AlpacaStrategy('paper-p1-clock', '10000', model_artifact=artifact, feed='iex').describe()
    binding = dict(
        market='ALPACA_US_EQUITY', account_id='paper-p1-clock',
        strategy_id=spec.strategy_id, instance_id='V179_P1', allocation_id='v179-p1',
    )
    assets.qualify(spec, binding, {'capital': D('10000'), 'cash': D('10000'), 'positions': {}})
    sched_win = schedule_window(service.calendar, spec.schedule, clock_state[0])
    assert sched_win is not None
    win = weekly_window(service.calendar, clock_state[0])

    for provider in (local_live, yahoo_live):
        data = StrategyData(assets, clock=advancing_clock, benchmark_provider=provider)
        ev = data.event(service, spec, binding, {'cash': '10000', 'positions': {}}, sched_win)
        b = ev['context']['benchmark'][BENCHMARK_SERIES]
        assert pd.Timestamp(b['signal_cutoff']) == pd.Timestamp(sched_win.signal_cutoff)
        assert pd.Timestamp(b['signal_cutoff']) < pd.Timestamp(b['acquired_at'])
        assert pd.Timestamp(b['acquired_at']) <= pd.Timestamp(b['observed_horizon'])
        assert pd.Timestamp(b['observed_horizon']) <= pd.Timestamp(ev['event_time'])
        # Strategy itself validates causality and produces a valid decision.
        dec = V179AlpacaStrategy('paper-p1-clock', '10000', model_artifact=artifact, feed='iex').decide(ev, {})
        assert dec.targets is not None and len(dec.targets) == len(ASSETS)

    # 4. Explicit received_at handling: valid preserved, future received_at rejected, pre-close rejected.
    explicit_df = bench.loc[prior_days, ['close']].copy()
    explicit_df['received_at'] = [cal.at(d, 'close') + timedelta(minutes=30) for d in prior_days]
    valid_path = tmp_path / 'bench_explicit_valid.parquet'
    explicit_df.to_parquet(valid_path)
    hist_explicit = LocalBenchmarkProvider(valid_path, clock=advancing_clock).history(
        BENCHMARK_SERIES, calendar=cal, days=prior_days, signal_cutoff=cutoff,
    )
    assert hist_explicit.records[-1]['observed_at'] == (cal.at(prior_days[-1], 'close') + timedelta(minutes=30)).to_pydatetime()
    assert hist_explicit.records[-1]['observed_at'] < hist_explicit.acquired_at

    future_obs_df = explicit_df.copy()
    future_obs_df.loc[prior_days[-1], 'received_at'] = clock_state[0] + timedelta(hours=2)
    future_obs_path = tmp_path / 'bench_future_obs.parquet'
    future_obs_df.to_parquet(future_obs_path)
    with pytest.raises(PreparationIncomplete, match='INCOMPLETE_BENCHMARK'):
        LocalBenchmarkProvider(future_obs_path, clock=advancing_clock).history(
            BENCHMARK_SERIES, calendar=cal, days=prior_days, signal_cutoff=cutoff,
        )

    preclose_df = explicit_df.copy()
    preclose_df.loc[prior_days[-1], 'received_at'] = cal.at(prior_days[-1], 'close') - timedelta(minutes=5)
    preclose_path = tmp_path / 'bench_preclose.parquet'
    preclose_df.to_parquet(preclose_path)
    with pytest.raises(PreparationIncomplete, match='INCOMPLETE_BENCHMARK'):
        LocalBenchmarkProvider(preclose_path, clock=advancing_clock).history(
            BENCHMARK_SERIES, calendar=cal, days=prior_days, signal_cutoff=cutoff,
        )

    # 5. Historical PIT replay (explicit knowledge_cutoff in the past with live wall-clock on provider):
    #    - Picks the revision known at knowledge_cutoff, never a later revision.
    #    - Fails closed when explicit received_at is after knowledge_cutoff.
    #    - Fails closed when snapshot lacks explicit received_at and acquired_at > knowledge_cutoff.
    pit_cutoff = (cal.at(prior_days[-1], 'close') + timedelta(hours=1)).to_pydatetime()
    live_wall = datetime(2026, 11, 20, 15, 0, 0, tzinfo=timezone.utc)
    rev_row = pd.DataFrame(
        {'close': [float(explicit_df.loc[prior_days[-1], 'close']) + 999.0],
         'received_at': [pd.Timestamp(pit_cutoff) + timedelta(hours=2)]},
        index=pd.DatetimeIndex([prior_days[-1]]),
    )
    pit_df = pd.concat([explicit_df, rev_row])
    pit_path = tmp_path / 'bench_pit_revisions.parquet'
    pit_df.to_parquet(pit_path)
    hist_pit = LocalBenchmarkProvider(pit_path, clock=lambda: live_wall).history(
        BENCHMARK_SERIES,
        calendar=cal,
        days=prior_days,
        signal_cutoff=cutoff,
        knowledge_cutoff=pit_cutoff,
    )
    assert hist_pit.knowledge_cutoff == pit_cutoff
    assert hist_pit.acquired_at == live_wall
    assert hist_pit.records[-1]['payload']['close'] == pytest.approx(float(explicit_df.loc[prior_days[-1], 'close']))

    # Explicit received_at after pit_cutoff -> rejected.
    late_pit_df = explicit_df.copy()
    late_pit_df.loc[prior_days[-1], 'received_at'] = pd.Timestamp(pit_cutoff) + timedelta(minutes=1)
    late_pit_path = tmp_path / 'bench_pit_late.parquet'
    late_pit_df.to_parquet(late_pit_path)
    with pytest.raises(PreparationIncomplete, match='INCOMPLETE_BENCHMARK'):
        LocalBenchmarkProvider(late_pit_path, clock=lambda: live_wall).history(
            BENCHMARK_SERIES, calendar=cal, days=prior_days, signal_cutoff=cutoff, knowledge_cutoff=pit_cutoff,
        )

    # Snapshot without explicit received_at cannot satisfy an earlier historical knowledge_cutoff.
    with pytest.raises(PreparationIncomplete, match='INCOMPLETE_BENCHMARK'):
        LocalBenchmarkProvider(BENCHMARK_PARQUET, clock=lambda: live_wall).history(
            BENCHMARK_SERIES, calendar=cal, days=prior_days, signal_cutoff=cutoff, knowledge_cutoff=pit_cutoff,
        )

    # 6. Future signal_cutoff (> acquired) must be rejected fail-closed.
    future_signal_cutoff = cal.at(days[pos + 1], 'close').to_pydatetime()
    with pytest.raises(PreparationIncomplete, match='INCOMPLETE_BENCHMARK'):
        local_live.history(
            BENCHMARK_SERIES, calendar=cal, days=days[pos - 250:pos + 2], signal_cutoff=future_signal_cutoff,
        )

    # 7. StrategyInstances isolation under advancing clock: Yahoo HTTP 503 blocks ONLY V179/V182,
    #    while V69 completes; switching to delayed-HTTP Yahoo provider allows V179/V182 to complete.
    iso_root = tmp_path / 'iso_host'
    iso_root.mkdir()
    iso_releases = iso_root / 'releases'
    pkg_179 = build_v179_package(
        account_id='paper-p1-clock', capital='10000', model_artifact=artifact,
        code_commit='5' * 40, destination=iso_root / 'v179.zip',
        evidence={'p1': True}, feed='iex',
    )
    pkg_182 = build_v182_package(
        account_id='paper-p1-clock', capital='5000', model_artifact=artifact,
        code_commit='6' * 40, destination=iso_root / 'v182.zip',
        evidence={'p1': True}, feed='iex',
    )
    install_package(iso_root / 'v179.zip', iso_releases)
    install_package(iso_root / 'v182.zip', iso_releases)
    b69 = dict(market='ALPACA_US_EQUITY', account_id='paper-p1-clock', strategy_id='V69_CAUSAL',
               instance_id='V69_CAUSAL', allocation_id='v69-original')
    b179 = dict(market='ALPACA_US_EQUITY', account_id='paper-p1-clock', strategy_id='V179_TREND_BLEND',
                instance_id='V179_TREND', allocation_id='v179-iso')
    b182 = dict(market='ALPACA_US_EQUITY', account_id='paper-p1-clock', strategy_id='V182_RECOVERY_BLEND',
                instance_id='V182_RECOVERY', allocation_id='v182-iso')
    dep_iso = DeploymentStore(iso_root / 'deployments.sqlite3')
    for bnd, man, sel in ((b179, pkg_179, 'iso-179'), (b182, pkg_182, 'iso-182')):
        dep_iso.register_instance(bnd)
        vw = dep_iso.for_instance(bnd['instance_id'])
        _promote(vw, man, sel)
        vw.close()
    dep_iso.close()

    iso_cfg = dict(
        releases=str(iso_releases),
        trusted_python=True,
        capital_policy=dict(
            currency='USD', budget='35000', fee_rate='0',
            mode=CapitalPolicyMode.SHARED_SAME_DIRECTION.value,
        ),
        instances=[
            dict(binding=b69, native_v69=True, funding={'capital': '20000', 'initial_cash': '20000'}),
            dict(binding=b179, funding={'capital': '10000', 'initial_cash': '10000'}),
            dict(binding=b182, funding={'capital': '5000', 'initial_cash': '5000'}),
        ],
    )
    failing_yahoo = YahooSP500TRProvider(
        transport=lambda url, timeout: (503, {}),
        clock=advancing_clock,
    )
    host_fail = StrategyInstances(
        iso_root, adapter, iso_cfg, clock=advancing_clock, revision='5' * 40, benchmark_provider=failing_yahoo,
    )
    for _ in range(6):
        host_fail.tick(service, win, clock_state[0], adapter.read_account_details())
        if host_fail.state['instances']['V69_CAUSAL']['state'] == 'WEEK_COMPLETE':
            break
    assert host_fail.state['instances']['V69_CAUSAL']['state'] == 'WEEK_COMPLETE'
    assert host_fail.state['instances']['V179_TREND']['state'] == 'PREPARATION_INCOMPLETE'
    assert 'BENCHMARK_HTTP_ERROR:^SP500TR:503' in host_fail.state['instances']['V179_TREND']['reason']
    assert host_fail.state['instances']['V182_RECOVERY']['state'] == 'PREPARATION_INCOMPLETE'
    host_fail.close()

    # Now run with delayed Yahoo HTTP provider under advancing clock -> V179 & V182 both succeed!
    host_ok = StrategyInstances(
        iso_root, adapter, iso_cfg, clock=advancing_clock, revision='5' * 40, benchmark_provider=yahoo_live,
    )
    for _ in range(6):
        host_ok.tick(service, win, clock_state[0], adapter.read_account_details())
        if all(
            host_ok.state['instances'][name]['state'] in {'RUNNING', 'WEEK_COMPLETE'}
            for name in ('V69_CAUSAL', 'V179_TREND', 'V182_RECOVERY')
        ):
            break
    assert host_ok.state['instances']['V69_CAUSAL']['state'] == 'WEEK_COMPLETE'
    assert host_ok.state['instances']['V179_TREND']['state'] == 'RUNNING'
    assert host_ok.state['instances']['V182_RECOVERY']['state'] == 'RUNNING'
    host_ok.close()
    store.db.close()
    adapter.store.db.close()


def test_position_preserving_monthly_model_refresh_rollback_recovery_and_guards(
    tmp_path, frozen_market_slice, frozen_market_history, monkeypatch
):
    """P1 regression: real Alpaca offline HTTP integration for artifact-only monthly model
    refresh while holding multiple securities, preserving holdings/cash/checkpoint/decisions,
    honoring order reconciliation boundaries, restart recovery, validation failure rollback,
    compatible rollback, and strict rejection of incompatible packages.
    """
    bars, _, _ = frozen_market_slice
    # Load full frozen target market to train exact causal truncated artifacts for Sep & Oct 2026.
    history, benchmark = frozen_market_history
    full_close = pd.DataFrame({symbol: frame['close'] for symbol, frame in history.items()})
    full_bench = benchmark['close']

    # Sep artifact trained strictly through 2026-09-25 (covers 2026-09, no 2026-10).
    art_sep = train_monthly_ridge_artifact(full_close.loc[:'2026-09-25'], full_bench.loc[:'2026-09-25'])
    assert '2026-09' in art_sep['models'] and '2026-10' not in art_sep['models']

    # Oct artifact trained after 2026-10-01 (first session of Oct 2026) completes close -> covers 2026-10.
    art_oct = train_monthly_ridge_artifact(full_close.loc[:'2026-10-01'], full_bench.loc[:'2026-10-01'])
    assert '2026-10' in art_oct['models']

    # Nov artifact trained after 2026-11-02 completes close (for testing failure/guards later).
    art_nov = train_monthly_ridge_artifact(full_close.loc[:'2026-11-02'], full_bench.loc[:'2026-11-02'])
    assert '2026-11' in art_nov['models']

    # Advancing clock starting on Week 1 Monday 2026-09-28 open (signal date 2026-09-25).
    clock_state = [datetime(2026, 9, 28, 13, 35, 0, tzinfo=timezone.utc)]

    def clock():
        return clock_state[0]

    def tick_clock():
        clock_state[0] = clock_state[0] + timedelta(milliseconds=50)
        return clock_state[0]

    class AccountClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock().astimezone(tz)

    monkeypatch.setattr('factorlab.integrations.alpaca.models.datetime', AccountClock)

    server = OfflineAlpacaPaperServer(
        account_id='paper-p1-refresh',
        initial_cash=D('40000'),
        bars=bars,
        now_fn=clock,
    )
    # Anchor prices to 2026-09-25 close for Week 1.
    server.last_prices = {
        s: D(str(round(float(bars[s].loc[:'2026-09-25', 'close'].iloc[-1]), 2)))
        for s in ASSETS
    }

    adapter = AlpacaAdapter(
        PaperHTTP(AlpacaConfig('key', 'secret', 'https://paper-api.alpaca.markets'), transport=server.paper_transport),
        tmp_path / 'account.sqlite3',
        limits=RiskLimits(D('50000'), D('50000'), D('50000'), 100),
    )
    client = MarketDataClient(Credentials('key', 'secret'), feed='iex', request=server.market_transport, now=tick_clock)
    service = MarketDataService.connect(client, MarketCache(tmp_path / 'history'), start='2025-08-01', end='2026-11-23')

    releases = tmp_path / 'releases'
    pkg_sep = build_v179_package(
        account_id='paper-p1-refresh', capital='10000', model_artifact=art_sep,
        code_commit='1' * 40, destination=tmp_path / 'v179-sep.zip',
        evidence={'month': '2026-09'}, feed='iex', migration='artifact_refresh',
    )
    pkg_oct = build_v179_package(
        account_id='paper-p1-refresh', capital='10000', model_artifact=art_oct,
        code_commit='2' * 40, destination=tmp_path / 'v179-oct.zip',
        evidence={'month': '2026-10'}, feed='iex', migration='artifact_refresh',
    )
    install_package(tmp_path / 'v179-sep.zip', releases)
    install_package(tmp_path / 'v179-oct.zip', releases)

    b_v69 = dict(market='ALPACA_US_EQUITY', account_id='paper-p1-refresh', strategy_id='V69_CAUSAL',
                 instance_id='V69_CAUSAL', allocation_id='v69-original')
    b_v179 = dict(market='ALPACA_US_EQUITY', account_id='paper-p1-refresh', strategy_id='V179_TREND_BLEND',
                  instance_id='V179_TREND', allocation_id='v179-usd')

    dep = DeploymentStore(tmp_path / 'deployments.sqlite3')
    dep.register_instance(b_v179)
    vw = dep.for_instance('V179_TREND')
    _promote(vw, pkg_sep, 'init-v179-sep')
    vw.close()
    dep.close()

    cfg = dict(
        releases=str(releases),
        trusted_python=True,
        capital_policy=dict(
            currency='USD', budget='35000', fee_rate='0',
            mode=CapitalPolicyMode.SHARED_SAME_DIRECTION.value,
        ),
        instances=[
            dict(binding=b_v69, native_v69=True, funding={'capital': '20000', 'initial_cash': '20000'}),
            dict(binding=b_v179, funding={'capital': '10000', 'initial_cash': '10000'}),
        ],
    )
    bench_provider = LocalBenchmarkProvider(BENCHMARK_PARQUET, clock=tick_clock)

    # --- Step 1: Week 1 (2026-09-28) executes under pkg_sep and opens multi-security holdings ---
    host = StrategyInstances(tmp_path, adapter, cfg, clock=tick_clock, revision='1' * 40, benchmark_provider=bench_provider)
    host.runner.executor.configure_portfolio_risk(
        'paper-p1-refresh', PortfolioRiskLimits(max_gross_exposure=D('100000')))
    win_w1 = weekly_window(service.calendar, clock())
    for _ in range(6):
        host.tick(service, win_w1, clock(), adapter.read_account_details())
        if (
            host.state['instances']['V69_CAUSAL']['state'] == 'WEEK_COMPLETE'
            and host.state['instances']['V179_TREND']['state'] == 'RUNNING'
            and host.store.plan(host.report()['V179_TREND']['task'])['phase'] == 'COMPLETE'
        ):
            break
    assert host.state['instances']['V69_CAUSAL']['state'] == 'WEEK_COMPLETE'
    assert host.state['instances']['V179_TREND']['state'] == 'RUNNING'
    account_id = b_v179['account_id']
    owner = b_v179['instance_id']
    native_cash = host.store.cash(account_id, 'V69_CAUSAL')
    native_holdings = dict(host.store.holdings(account_id, 'V69_CAUSAL'))
    cash_before_funding = host.store.cash(account_id, owner)
    for event_id, source, destination, amount in (
        ('monthly-model-contribution', None, owner, D('1000')),
        ('monthly-model-withdrawal', owner, None, D('500')),
    ):
        change = host.capital.change(account_id=account_id, event_id=event_id,
            source=source, destination=destination, amount=amount)
        assert change.status == 'COMPLETE' and change.applied == amount
    assert host.store.cash(account_id, owner) == cash_before_funding + D('500')
    assert host.store.allocation_basis(account_id, owner)['capital'] == D('10000')
    assert host.store.allocation(account_id, owner)['capital'] == D('10500')
    history_before = list(host.capital.history(account_id))
    performance_before = host.capital.performance(account_id, owner)
    assert performance_before['returns'].capital_in == D('1000')
    assert performance_before['returns'].capital_out == D('500')
    holdings_before = dict(host.store.holdings('paper-p1-refresh', 'V179_TREND'))
    cash_before = host.store.cash('paper-p1-refresh', 'V179_TREND')
    ckpt_before = dict(host.views['V179_TREND'].checkpoint())
    watermark_before = host.views['V179_TREND'].snapshot()['watermark']
    posts_before_refresh = len(server.posts)
    risk_before_refresh = host.runner.executor.portfolio_risk_snapshot(account_id)
    assert risk_before_refresh.valid, risk_before_refresh.missing
    risk_nav_before = decode(json.loads(host.store.db.execute(
        'SELECT payload FROM portfolio_risk_nav WHERE account=?', (account_id,)).fetchone()[0]))
    w1_plan_id = host.report()['V179_TREND']['task']
    assert len([s for s, q in holdings_before.items() if q > 0]) >= 2
    assert ckpt_before['checkpoint']['last_week'] == [2026, 40]
    assert ckpt_before['checkpoint']['last_ridge_month'] == '2026-09'

    pending_plan = host.runner.executor.create(account_id=account_id, strategy_id=owner,
        strategy_version=host.instances[owner].spec.version,
        trading_session='2026-09-28', rebalance_id='before-monthly-refresh',
        weights={}, owned_symbols=('AAPL',), quantity_deltas={'AAPL': D('1')},
        now=tick_clock())
    pending_request = host.store.plan(pending_plan)['request']
    assert host.pending_commitments(account_id) == {owner: None}
    blocked_withdrawal = host.capital.change(account_id=account_id,
        event_id='withdraw-before-monthly-reconciliation', source=owner, destination=None,
        amount=D('1'))
    assert blocked_withdrawal.status == 'INSUFFICIENT_CAPITAL'
    assert blocked_withdrawal.applied == 0
    history_before = list(host.capital.history(account_id))

    # --- Step 2: Order-reconciliation boundary (unconfirmed/untracked & open partial orders MUST block refresh) ---
    # 2a. Simulate an untracked broker open order -> reconcile() reports untracked_orders -> MUST block!
    host.views['V179_TREND'].request(
        pkg_oct,
        model_refresh_candidate(b_v179, pkg_oct, expected_active=pkg_sep['package_id'], selection_id='refresh-2026-10'),
    )
    server.orders_by_cid['untracked-ext-order'] = {
        'id': 'alpaca-ext-1', 'client_order_id': 'untracked-ext-order', 'symbol': 'AAPL',
        'side': 'buy', 'type': 'limit', 'time_in_force': 'day', 'qty': '1', 'filled_qty': '0',
        'filled_avg_price': None, 'limit_price': str(server.last_prices['AAPL']),
        'status': 'new', 'created_at': clock().isoformat().replace('+00:00', 'Z'),
        'updated_at': clock().isoformat().replace('+00:00', 'Z'),
    }
    host.tick(service, win_w1, clock(), adapter.read_account_details())
    assert host.state['instances']['V179_TREND']['state'] == 'SWITCHING'
    assert host.views['V179_TREND'].pending()['reason'] == 'ORDER_STATE_UNCONFIRMED'
    assert host.views['V179_TREND'].snapshot()['active'] == pkg_sep['package_id']

    # 2b. Cancel untracked order and verify an owned open partially-filled order (with UNKNOWN/open state)
    #     ALSO blocks refresh at WAIT_TERMINAL_ORDERS / ORDER_STATE_UNCONFIRMED until reconciled & terminal!
    server.orders_by_cid['untracked-ext-order']['status'] = 'canceled'
    orig_reconcile = host.controllers['V179_TREND'].adapter.reconcile

    def partial_open_reconcile():
        facts = orig_reconcile()
        facts['orders'] = list(facts['orders']) + [
            dict(client_id='sim-partial-child', status='PARTIALLY_FILLED', reduce_only=False)
        ]
        return facts

    orig_cancel = host.controllers['V179_TREND'].adapter.cancel
    canceled_ids = []
    host.controllers['V179_TREND'].adapter.reconcile = partial_open_reconcile
    host.controllers['V179_TREND'].adapter.cancel = lambda cid: canceled_ids.append(cid)
    host.tick(service, win_w1, clock(), adapter.read_account_details())
    assert canceled_ids == ['sim-partial-child']
    assert host.state['instances']['V179_TREND']['state'] == 'SWITCHING'
    assert host.views['V179_TREND'].pending()['reason'] == 'WAIT_TERMINAL_ORDERS'
    assert host.views['V179_TREND'].snapshot()['active'] == pkg_sep['package_id']

    # Restore real reconcile/cancel now that all orders are reconciled and terminal.
    host.controllers['V179_TREND'].adapter.reconcile = orig_reconcile
    host.controllers['V179_TREND'].adapter.cancel = orig_cancel

    # --- Step 3: Interruption during activation callback + restart recovery ---
    def fail_once(version):
        raise OSError('simulated crash before activation callback completes')

    host.controllers['V179_TREND'].adapter.activated = fail_once
    host.tick(service, win_w1, clock(), adapter.read_account_details())
    assert host.views['V179_TREND'].pending() is None
    assert host.views['V179_TREND'].activation_callback()['reason'] == 'OSError'
    assert host.state['instances']['V179_TREND']['state'] == 'SWITCHING'
    host.close()

    # Restart host process -> finishes activation callback cleanly, ZERO new trades, holdings/cash/checkpoint preserved!
    host = StrategyInstances(tmp_path, adapter, cfg, clock=tick_clock, revision='1' * 40, benchmark_provider=bench_provider)
    host.tick(service, win_w1, clock(), adapter.read_account_details())
    assert host.views['V179_TREND'].pending() is None
    assert host.views['V179_TREND'].activation_callback() is None
    assert host.views['V179_TREND'].snapshot()['active'] == pkg_oct['package_id']
    assert host.views['V179_TREND'].snapshot()['previous'] == pkg_sep['package_id']
    assert host.state['instances']['V179_TREND']['state'] == 'RUNNING'
    assert len(server.posts) == posts_before_refresh  # ZERO new trades from model refresh!
    assert host.store.holdings('paper-p1-refresh', 'V179_TREND') == holdings_before
    assert host.store.cash('paper-p1-refresh', 'V179_TREND') == cash_before
    assert host.views['V179_TREND'].checkpoint() == ckpt_before
    assert host.views['V179_TREND'].snapshot()['watermark'] == watermark_before
    risk_after_refresh = host.runner.executor.portfolio_risk_snapshot(account_id)
    assert risk_after_refresh.valid, risk_after_refresh.missing
    assert risk_after_refresh.gross_exposure == risk_before_refresh.gross_exposure
    assert risk_after_refresh.drawdown == risk_before_refresh.drawdown
    risk_nav_after = decode(json.loads(host.store.db.execute(
        'SELECT payload FROM portfolio_risk_nav WHERE account=?', (account_id,)).fetchone()[0]))
    assert risk_nav_after['peak'] == risk_nav_before['peak']
    assert risk_nav_after['initial_flow'] == risk_nav_before['initial_flow']
    allocation = host.instances[owner].allocation(adapter.recover())
    assert allocation['allocation_id'] == b_v179['allocation_id']
    assert allocation['capital'] == D('10500')
    assert host.instances[owner].runtime.adapter.allocation['capital'] == D('10000')
    settled_plan = host.store.plan(pending_plan)
    assert settled_plan['phase'] == 'COMPLETE' and settled_plan['abandoned']
    assert settled_plan['request'] == pending_request
    assert host.store.orders(pending_plan) == []
    assert list(host.capital.history(account_id)) == history_before
    performance_after = host.capital.performance(account_id, owner)
    for key in ('realized_pnl', 'unrealized_pnl', 'execution_fees', 'funding', 'corporate_cash_flow'):
        assert performance_after[key] == performance_before[key]
    for key in ('initial_capital', 'capital_in', 'capital_out', 'absolute_pnl', 'twr'):
        assert getattr(performance_after['returns'], key) == getattr(performance_before['returns'], key)
    assert host.store.cash(account_id, 'V69_CAUSAL') == native_cash
    assert host.store.holdings(account_id, 'V69_CAUSAL') == native_holdings

    # --- Step 4: Next natural-week open (2026-10-05) uses NEW 2026-10 model; old decisions retain pkg_sep ---
    clock_state[0] = datetime(2026, 10, 5, 13, 35, 0, tzinfo=timezone.utc)
    server.last_prices = {
        s: D(str(round(float(bars[s].loc[:'2026-10-02', 'close'].iloc[-1]), 2)))
        for s in ASSETS
    }
    win_w2 = weekly_window(service.calendar, clock())
    for _ in range(6):
        host.tick(service, win_w2, clock(), adapter.read_account_details())
        if (
            host.state['instances']['V179_TREND']['state'] == 'RUNNING'
            and host.views['V179_TREND'].checkpoint()['checkpoint']['last_week'] == [2026, 41]
            and host.store.plan(host.report()['V179_TREND']['task'])['phase'] == 'COMPLETE'
        ):
            break
    assert host.views['V179_TREND'].checkpoint()['checkpoint']['last_week'] == [2026, 41]
    assert host.views['V179_TREND'].checkpoint()['checkpoint']['last_ridge_month'] == '2026-10'
    assert host.views['V179_TREND'].checkpoint()['checkpoint']['model_artifact_sha256'] == art_oct['artifact_sha256']
    assert len(server.posts) > posts_before_refresh
    # Old Week 1 decision and plan stay permanently bound to pkg_sep; Week 2 bound to pkg_oct!
    decision_versions = [
        (r['version'], r['watermark'])
        for r in host.views['V179_TREND'].db.execute(
            'SELECT version, watermark FROM instance_decisions WHERE instance_id=? ORDER BY rowid',
            ('V179_TREND',),
        ).fetchall()
    ]
    assert (pkg_sep['package_id'], 'natural_week_open:2026-09-28') in decision_versions
    assert (pkg_oct['package_id'], 'natural_week_open:2026-10-05') in decision_versions
    w1_plan = host.store.plan(w1_plan_id)
    w2_plan = host.store.plan(host.report()['V179_TREND']['task'])
    assert w1_plan['request']['signal_inputs']['package_id'] == pkg_sep['package_id']
    assert w2_plan['request']['signal_inputs']['package_id'] == pkg_oct['package_id']
    assert w1_plan['id'] != w2_plan['id']

    # --- Step 5: Model validation failures (rewritten history & smuggled code) fail closed & rollback ---
    # 5a. Rewritten historical month Ridge intercept (valid artifact_sha256, violates history immutability).
    art_rewritten = json.loads(json.dumps(art_nov))
    art_rewritten['models']['2026-09']['ridge_intercept'] += 0.5
    art_rewritten['artifact_sha256'] = canonical_artifact_digest(art_rewritten)
    pkg_rewritten = build_v179_package(
        account_id='paper-p1-refresh', capital='10000', model_artifact=art_rewritten,
        code_commit='3' * 40, destination=tmp_path / 'v179-rewritten.zip',
        evidence={'month': '2026-11-rewritten'}, feed='iex', migration='artifact_refresh',
    )
    install_package(tmp_path / 'v179-rewritten.zip', releases)
    host.views['V179_TREND'].request(
        pkg_rewritten,
        model_refresh_candidate(b_v179, pkg_rewritten, expected_active=pkg_oct['package_id'], selection_id='bad-history'),
    )
    posts_before_bad = len(server.posts)
    holdings_w2 = dict(host.store.holdings('paper-p1-refresh', 'V179_TREND'))
    cash_w2 = host.store.cash('paper-p1-refresh', 'V179_TREND')
    ckpt_w2 = dict(host.views['V179_TREND'].checkpoint())
    # Tick 1: fails verify_artifact_refresh_packages -> enters ROLLBACK (artifact_refresh); Tick 2: completes rollback!
    host.tick(service, win_w2, clock(), adapter.read_account_details())
    assert host.views['V179_TREND'].pending()['phase'] == 'ROLLBACK'
    host.tick(service, win_w2, clock(), adapter.read_account_details())
    assert host.views['V179_TREND'].pending() is None
    assert host.views['V179_TREND'].snapshot()['active'] == pkg_oct['package_id']
    assert host.store.holdings('paper-p1-refresh', 'V179_TREND') == holdings_w2
    assert host.store.cash('paper-p1-refresh', 'V179_TREND') == cash_w2
    assert len(server.posts) == posts_before_bad

    # 5b. Smuggled executable Python statement inside model_artifact.py -> rejected by pure-AST validator
    #     BEFORE any worker subprocess is spawned or candidate module is imported (zero execution!).
    smuggle_sentinel = tmp_path / 'smuggled-executed.txt'
    smuggle_src = tmp_path / 'smuggle-src'
    smuggle_src.mkdir()
    oct_release = releases / pkg_oct['package_id']
    (smuggle_src / 'strategy.py').write_bytes((oct_release / 'strategy.py').read_bytes())
    (smuggle_src / 'model_artifact.py').write_bytes(
        (
            dump_artifact_python_module(art_nov)
            + f'\nopen({str(smuggle_sentinel)!r}, "w").write("EXECUTED")\n'
        ).encode('utf-8')
    )
    smuggle_manifest = dict(pkg_oct)
    smuggle_manifest.pop('package_id')
    smuggle_manifest['evidence'] = {'month': '2026-11-smuggled', 'model_artifact_sha256': art_nov['artifact_sha256']}
    smuggle_manifest['model_artifact'] = dict(
        pkg_oct['model_artifact'],
        artifact_sha256=art_nov['artifact_sha256'],
        covered_end=art_nov['covered_end'],
        fitted_months=len(art_nov['models']),
    )
    pkg_smuggled = build_package(smuggle_src, smuggle_manifest, tmp_path / 'v179-smuggled.zip')
    install_package(tmp_path / 'v179-smuggled.zip', releases)
    # Even direct LoadedStrategy.from_strategy_package rejects BEFORE spawning worker / importing module.
    with pytest.raises(ValueError, match='model artifact module'):
        LoadedStrategy.from_strategy_package(releases / pkg_smuggled['package_id'], trusted=True)
    assert not smuggle_sentinel.exists()
    host.views['V179_TREND'].request(
        pkg_smuggled,
        model_refresh_candidate(b_v179, pkg_smuggled, expected_active=pkg_oct['package_id'], selection_id='bad-ast'),
    )
    host.tick(service, win_w2, clock(), adapter.read_account_details())
    assert not smuggle_sentinel.exists()
    assert pkg_smuggled['package_id'] not in host.loaded
    assert host.views['V179_TREND'].pending()['phase'] == 'ROLLBACK'
    host.tick(service, win_w2, clock(), adapter.read_account_details())
    assert host.views['V179_TREND'].pending() is None
    assert host.views['V179_TREND'].snapshot()['active'] == pkg_oct['package_id']
    assert not smuggle_sentinel.exists()
    assert len(server.posts) == posts_before_bad

    # --- Step 6: Compatible model rollback (pkg_oct -> pkg_sep) while holding positions ---
    host.views['V179_TREND'].rollback('operator_compatible_rollback', expected_active=pkg_oct['package_id'])
    assert host.views['V179_TREND'].pending()['policy'] == 'artifact_refresh'
    host.tick(service, win_w2, clock(), adapter.read_account_details())
    assert host.views['V179_TREND'].pending() is None
    assert host.views['V179_TREND'].snapshot()['active'] == pkg_sep['package_id']
    assert host.store.holdings('paper-p1-refresh', 'V179_TREND') == holdings_w2
    assert host.store.cash('paper-p1-refresh', 'V179_TREND') == cash_w2
    assert host.views['V179_TREND'].checkpoint() == ckpt_w2  # checkpoint preserved (no week rewind!)
    assert len(server.posts) == posts_before_bad

    # --- Step 7: Incompatible packages MUST NOT bypass wait_flat via artifact_refresh ---
    # 7a. Changed configuration (omit_sndk=True) rejected at request().
    art_no_sndk = train_monthly_ridge_artifact(full_close.loc[:'2026-10-01'], full_bench.loc[:'2026-10-01'], omit_sndk=True)
    pkg_incompat_cfg = build_v179_package(
        account_id='paper-p1-refresh', capital='10000', model_artifact=art_no_sndk,
        code_commit='4' * 40, destination=tmp_path / 'v179-nosndk.zip',
        evidence={'month': '2026-10-nosndk'}, feed='iex', omit_sndk=True, migration='artifact_refresh',
    )
    with pytest.raises(ValueError, match='incompatible artifact_refresh'):
        host.views['V179_TREND'].request(
            pkg_incompat_cfg,
            model_refresh_candidate(b_v179, pkg_incompat_cfg, expected_active=pkg_sep['package_id'], selection_id='bad-cfg'),
        )

    # 7b. Modified strategy.py code file rejected at request().
    code_mod_src = tmp_path / 'code-mod-src'
    code_mod_src.mkdir()
    (code_mod_src / 'strategy.py').write_text(
        (oct_release / 'strategy.py').read_text(encoding='utf-8') + '\n# modified strategy logic\n',
        encoding='utf-8',
    )
    (code_mod_src / 'model_artifact.py').write_text(dump_artifact_python_module(art_oct), encoding='utf-8')
    code_mod_manifest = dict(pkg_oct)
    code_mod_manifest.pop('package_id')
    code_mod_manifest['evidence'] = {'month': '2026-10-codemod', 'model_artifact_sha256': art_oct['artifact_sha256']}
    pkg_codemod = build_package(code_mod_src, code_mod_manifest, tmp_path / 'v179-codemod.zip')
    with pytest.raises(ValueError, match='incompatible artifact_refresh: non-artifact strategy code files changed'):
        host.views['V179_TREND'].request(
            pkg_codemod,
            model_refresh_candidate(b_v179, pkg_codemod, expected_active=pkg_sep['package_id'], selection_id='bad-code'),
        )

    # 7c. Ordinary wait_flat package while holding positions STILL waits at WAIT_OLD_POSITIONS!
    pkg_wait_flat = build_v179_package(
        account_id='paper-p1-refresh', capital='10000', model_artifact=art_nov,
        code_commit='5' * 40, destination=tmp_path / 'v179-waitflat.zip',
        evidence={'month': '2026-11-waitflat'}, feed='iex', migration='wait_flat',
    )
    install_package(tmp_path / 'v179-waitflat.zip', releases)
    _promote(host.views['V179_TREND'], pkg_wait_flat, 'ordinary-wait-flat')
    host.tick(service, win_w2, clock(), adapter.read_account_details())
    assert host.views['V179_TREND'].pending()['reason'] == 'WAIT_OLD_POSITIONS'
    assert host.views['V179_TREND'].snapshot()['active'] == pkg_sep['package_id']
    assert len(server.posts) == posts_before_bad

    host.close()
    adapter.store.db.close()
