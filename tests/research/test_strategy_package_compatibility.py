"""Actual package decisions, with daily cash compatibility distinguished from refusals."""
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict
from decimal import Decimal as D
import importlib.util
import json
from pathlib import Path

import pandas as pd
import pytest

from factorlab.research.strategy_package_replay import run_replay, validate_definition
from factorlab.strategies.loader import LoadedStrategy
from factorlab.strategies.package import build_package, install_package
from factorlab.strategies.protocol import V2
from factorlab.trading.storage import dumps, decode

ROOT = Path(__file__).resolve().parents[2]


def _module(path):
    spec = importlib.util.spec_from_file_location('compatibility_reference', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _roundtrip(value):
    return decode(json.loads(dumps(value)))


def _package(tmp_path, strategy, source, configuration=None, bundled_runtime=None):
    directory = tmp_path / 'source'
    directory.mkdir(parents=True)
    (directory / 'strategy.py').write_text(source, encoding='utf-8')
    files = {'strategy.py': ''}
    if bundled_runtime is not None:
        (directory / 'runtime.py').write_bytes(bundled_runtime.read_bytes())
        files['runtime.py'] = ''
    spec = strategy.describe()
    fields = asdict(spec)
    requirements = {key: fields[key] for key in ('data', 'schedule', 'state', 'capital', 'execution')}
    requirements['capital']['requested'] = str(spec.capital['requested'])
    archive = tmp_path / 'strategy.zip'
    manifest = build_package(directory, dict(schema_version=2, interface=V2,
        strategy_id=spec.strategy_id, strategy_version=spec.version, market=spec.market,
        account_id=spec.account_id, symbols=spec.symbols, execution_mode=spec.decision_kind,
        requirements=requirements, code_commit='a'*40, entrypoint='strategy:Strategy',
        files=files, package=bundled_runtime is not None, configuration=configuration or {}, dependencies=[],
        evidence={'fixture': 'synthetic-compatibility'}, migration='wait_flat'), archive)
    release, _ = install_package(archive, tmp_path / 'releases')
    return release, manifest


def _inputs(tmp_path, package_id, symbols, dates, prices=None):
    sessions = [dict(date=str(day.date()), open=day.strftime('%Y-%m-%dT14:30:00Z'),
                     close=day.strftime('%Y-%m-%dT21:00:00Z')) for day in dates]
    rows = [dict(date=str(day.date()), instrument_id=symbol,
                 raw_open=float(prices[i] if prices is not None else 100),
                 raw_close=float(prices[i] if prices is not None else 100),
                 volume=100000., halted=False, no_price_limit=True)
            for i, day in enumerate(dates) for symbol in symbols]
    values = dict(bars=rows,
        calendar=dict(market='US', timezone='America/New_York', calendar_id='replay-us',
                      version='synthetic', sessions=sessions),
        securities=[dict(instrument_id=s, symbol=s, market='US', exchange='XNYS',
            asset_class='equity', currency='USD', security_type='common_stock',
            listing_date='2020-01-01', delisting_date=None, valid_from='2020-01-01', valid_to=None,
            available_at='2020-01-01T00:00:00Z', source_identity='synthetic', evidence='synthetic', board='main')
            for s in symbols],
        fees=dict(version='zero', periods=[dict(start='2020-01-01', end='2030-01-01', buy_bps=0, sell_bps=0)]),
        actions=dict(version='none', coverage_start=str(dates[0].date()), coverage_end=str(dates[-1].date()),
                     instrument_ids=symbols, events=[]),
        benchmark=[dict(date=str(day.date()), benchmark_nav=1.) for day in dates])
    inputs = {}
    for key, value in values.items():
        path = tmp_path / (key + '.json')
        path.write_text(json.dumps(value), encoding='utf-8')
        inputs[key] = path
    definition = dict(schema_version=1, package_id=package_id, market='us_equity', symbols=symbols,
        window=dict(start=dates[0].strftime('%Y-%m-%dT00:00:00Z'),
                    end=dates[-1].strftime('%Y-%m-%dT23:59:59Z'),
                    warmup_start=dates[0].strftime('%Y-%m-%dT00:00:00Z')),
        account=dict(initial_cash=10000., currency='USD'),
        execution=dict(schedule='previous_close_next_open', gross_cap=.8),
        data=dict(source_kind='SYNTHETIC', source_id='compatibility', data_version='1'),
        evaluation=dict(benchmark='benchmark'), output_level='full')
    return definition, inputs


def test_daily_dualma_package_preserves_crossovers_hold_and_next_open_accounting(tmp_path):
    from factorlab.strategies.dual_ma import crossover_indicators
    module = _module(ROOT / 'examples/strategy_package_research/dual_ma.py')
    strategy = module.DailyDualMA()
    source = (ROOT / 'examples/strategy_package_research/dual_ma.py').read_text()
    release, manifest = _package(tmp_path, strategy, source + '\nStrategy = DailyDualMA\n')
    prices = [100.]*20 + [110.]*10 + [80.]*10 + [120.]*10
    dates = pd.bdate_range('2026-01-05', periods=len(prices))
    definition, inputs = _inputs(tmp_path, manifest['package_id'], ['SPY'], dates, prices)
    out = tmp_path / 'out'
    summary = run_replay(release, definition, inputs, out)
    events = json.loads((out / 'events.json').read_text())
    receipts = json.loads((out / 'decisions.json').read_text())
    _, _, buys, sells = crossover_indicators(pd.Series(prices), 5, 20)
    expected_targets = []
    cash, shares = 10000., 0
    pending = None
    expected_nav = []
    for i, price in enumerate(prices):
        if pending is not None:
            desired = int((cash + shares*price)*pending/price)
            cash -= (desired-shares)*price
            shares = desired
        target = {'SPY': '.8'} if buys.iloc[i] else {'SPY': '0'} if sells.iloc[i] else {}
        expected_targets.append(target)
        pending = float(next(iter(target.values()))) if target else None
        expected_nav.append((cash+shares*price)/10000.)
        direct = strategy.decide(events[i], {})
        assert {s: D(w) for s, w in receipts[i]['decision']['targets'].items()} == direct.targets
        assert direct.targets == {s: D(w) for s, w in target.items()}
        assert receipts[i]['decision']['state'] == {}
    assert sum(bool(t) for t in expected_targets) == 3
    nav = pd.read_parquet(out / 'nav.parquet')
    assert nav.nav.to_list() == pytest.approx(expected_nav, abs=1e-12)
    assert summary['final_cash'] == pytest.approx(cash)
    trades = pd.read_parquet(out / 'trades.parquet')
    expected_trade_days = [dates[i+1] for i, target in enumerate(expected_targets[:-1]) if target]
    assert trades.date.to_list() == expected_trade_days
    assert events[20]['account']['positions']['SPY']['quantity'] == 0
    assert events[21]['account']['positions']['SPY']['quantity'] > 0


@pytest.mark.parametrize('variant', ['v179', 'v182'])
def test_native_blend_package_numerical_weekly_checkpoint_and_financial_refusal(tmp_path, variant):
    from factorlab.strategies.v179_v182 import ASSETS, BENCHMARK_SERIES, original_plan_quantities, to_adjusted_holdings
    from factorlab.strategies import v179_v182_runtime as runtime
    from factorlab.integrations.alpaca.market_data.sessions import AlpacaSessionCalendar
    fixture = ROOT / 'tests/fixtures/v179_v182_original/fixtures/target'
    bars = {s: pd.read_parquet(fixture / (s+'.parquet')).loc[:'2026-10-02'].tail(252) for s in ASSETS}
    benchmark = pd.read_parquet(fixture / 'benchmark.parquet').loc[:'2026-10-02'].tail(252)['close']
    artifact = json.loads((ROOT / 'examples/v179_v182_alpaca/artifacts/v179_v182_ridge_target.json').read_text())
    cls = runtime.V179AlpacaStrategy if variant == 'v179' else runtime.V182AlpacaStrategy
    strategy = cls('research', '10000', model_artifact=artifact)
    builder = runtime.build_v179_package if variant == 'v179' else runtime.build_v182_package
    manifest = builder(account_id='research', capital='10000', model_artifact=artifact,
        code_commit='a'*40, destination=tmp_path / 'blend.zip', evidence={'fixture': 'frozen-causal'})
    release, _ = install_package(tmp_path / 'blend.zip', tmp_path / 'releases')
    days = benchmark.index.append(pd.bdate_range('2026-10-05', '2026-10-06'))
    calendar_rows = [dict(date=str(d.date()), open='09:30', close='16:00') for d in days]
    coverage_start, coverage_end = str((days[0]-pd.Timedelta(days=7)).date()), str(days[-1].date())
    calendar = AlpacaSessionCalendar(calendar_rows, coverage_start=coverage_start, coverage_end=coverage_end)
    factors = {s: D(2) if s == 'AAPL' else D(1) for s in ASSETS}
    steps = dict.fromkeys(ASSETS, D('.001'))
    holdings = dict.fromkeys(ASSETS, D(0))
    holdings['AAPL'] = D(3)
    def observation(day, payload):
        at = pd.Timestamp(day).tz_localize('UTC') + pd.Timedelta(hours=20)
        return dict(effective_at=at, observed_at=at, source='frozen', payload=payload)
    event = dict(protocol=V2, binding=dict(market='ALPACA_US_EQUITY', account_id='research',
        strategy_id=strategy.describe().strategy_id, instance_id='fixture', allocation_id='cash'),
        event_id='monday', event_time=pd.Timestamp('2026-10-05T13:30:00Z'), data_type='closed_bar',
        account={}, allocation=dict(cash='10000', positions=holdings), symbols={s: dict(history={'closed_bar': [
            observation(day, dict(session=str(day.date()), adjusted_close=float(row.close), adjusted_volume=float(row.volume)))
            for day, row in frame.iterrows()]}) for s, frame in bars.items()},
        context=dict(execution_session='2026-10-05', calendar=calendar_rows,
            coverage_start=coverage_start, coverage_end=coverage_end, factors=factors, quantity_steps=steps,
            benchmark={BENCHMARK_SERIES: dict(series_id=BENCHMARK_SERIES,
                history=[observation(day, dict(session=str(day.date()), close=float(value)))
                         for day, value in benchmark.items()])}))
    for context in event['symbols'].values():
        context['watermark'] = '2026-10-02'
        context['observations'] = {'closed_bar': context['history']['closed_bar'][-1]}
    native = strategy.strategy_cls(artifact).decide(dict(session='2026-10-05', calendar=calendar,
        close=pd.DataFrame({s: b.close for s, b in bars.items()}),
        volume=pd.DataFrame({s: b.volume for s, b in bars.items()}), market_index=benchmark,
        benchmark_series=BENCHMARK_SERIES, holdings=to_adjusted_holdings(holdings, factors), cash=10000.), {})
    _, expected = original_plan_quantities(native, raw_holdings=holdings, factors=factors, quantity_steps=steps)
    with closing(LoadedStrategy.from_strategy_package(release, trusted=True)) as loaded:
        assert loaded.spec == strategy.describe()
        first = loaded.decide(event, {})
        assert dumps(asdict(first)) == dumps(asdict(strategy.decide(event, {})))
        assert first.targets == expected and first.targets
        assert first.state['last_weights'] == pytest.approx(native['weights'], abs=1e-12)
        checkpoint = first.state['checkpoint']
        assert checkpoint['last_signal_date'] == '2026-10-02'
        assert checkpoint['last_execution_session'] == '2026-10-05'
        assert checkpoint['last_week'] == [2026, 41]
        assert loaded.decide(event, _roundtrip(first.state)).targets == {}
        tuesday = deepcopy(event)
        tuesday.update(event_id='tuesday', event_time=pd.Timestamp('2026-10-06T13:30:00Z'))
        tuesday['context']['execution_session'] = '2026-10-06'
        second = loaded.decide(tuesday, _roundtrip(first.state))
        assert second.targets == {} and second.state == first.state
        assert dumps(asdict(second)) == dumps(asdict(strategy.decide(tuesday, _roundtrip(first.state))))
    definition, inputs = _inputs(tmp_path, manifest['package_id'], list(ASSETS), pd.bdate_range('2026-10-05', periods=3))
    with pytest.raises(ValueError, match='unsupported decision capability.*target weights.*grid/order matching'):
        run_replay(release, definition, inputs, tmp_path / 'refused')


def test_funding_package_decision_state_parity_and_financial_refusal(tmp_path):
    from factorlab.strategies.funding_carry_runtime import FundingCarryStrategy
    config = json.loads((ROOT / 'configs/research/p14_04_alpha_discovery.json').read_text())
    strategy = FundingCarryStrategy('research', config)
    release, manifest = _package(tmp_path, strategy,
        'from .runtime import FundingCarryStrategy\nStrategy = FundingCarryStrategy\n',
        dict(account_id='research', research_config=config),
        bundled_runtime=ROOT / 'src/factorlab/strategies/funding_carry_runtime.py')
    now = pd.Timestamp('2025-01-02T00:00Z')
    symbol = strategy.describe().symbols[0]
    event = dict(event_time=now, data_type='closed_bar', symbols={symbol: dict(history={
        'closed_bar': [dict(effective_at=now, observed_at=now, payload=dict(
            opened_at=now-pd.Timedelta(hours=1), close='100', quote_volume='10000000'))],
        'funding_forecast': [dict(effective_at=now, observed_at=now, payload=dict(funding_rate='999'))],
        'funding_settlement': [dict(effective_at=now, observed_at=now, payload=dict(
            event_id='settled', funding_rate='.001', mark_price='100'))]})})
    event.update(protocol=V2, binding=dict(market='BINANCE_USDM', account_id='research',
        strategy_id=strategy.describe().strategy_id, instance_id='fixture', allocation_id='cash'),
        event_id='funding-warmup', account={}, allocation={}, context={})
    context = event['symbols'][symbol]
    # Forecasts are not a declared input: exclusion is tested against direct runtime only.
    forecast = context['history'].pop('funding_forecast')
    direct_with_forecast = deepcopy(event)
    direct_with_forecast['symbols'][symbol]['history']['funding_forecast'] = forecast
    context.update(watermark=now.isoformat(), observations={})
    for history in context['history'].values():
        for observation in history:
            observation['source'] = 'synthetic-official'
    with closing(LoadedStrategy.from_strategy_package(release, trusted=True)) as loaded:
        assert loaded.spec == strategy.describe()
        first = loaded.decide(event, {})
        assert dumps(asdict(first)) == dumps(asdict(strategy.decide(event, {})))
        assert first.targets == strategy.decide(direct_with_forecast, {}).targets
        assert len(first.targets) == 30 and set(first.targets.values()) == {D(0)}
        assert len(first.state['funding'][symbol]) == 1
        restored = _roundtrip(first.state)
        replay = loaded.decide(event, restored)
        assert replay.targets == {} and replay.state == restored
        assert dumps(asdict(replay)) == dumps(asdict(strategy.decide(event, restored)))
    definition, _ = _inputs(tmp_path, manifest['package_id'], strategy.describe().symbols, pd.bdate_range('2026-10-05', periods=3))
    definition['market'] = 'binance_usdm'
    with pytest.raises(ValueError, match='Binance funding/grid replay is not implemented'):
        validate_definition(definition)


@pytest.mark.parametrize('kind', ['funding', 'volatility'])
def test_actual_adaptive_grid_package_parity_and_financial_refusal(tmp_path, kind, monkeypatch):
    # Reuse the native fixture/package builder, not a target-weight substitute.
    monkeypatch.syspath_prepend(str(ROOT / 'tests/integrations'))
    from test_demo_adaptive_grid_v2 import fixture, package_strategy
    strategy, event = fixture(kind)
    with closing(package_strategy(tmp_path, strategy)) as loaded:
        assert loaded.spec == strategy.describe()
        first = loaded.decide(event, {})
        assert first.orders and first.orders[0].limit_price > 0
        assert dumps(asdict(first)) == dumps(asdict(strategy.decide(event, {})))
        restored = _roundtrip(first.state)
        assert dumps(asdict(loaded.decide(event, restored))) == dumps(asdict(strategy.decide(event, restored)))
    definition, _ = _inputs(tmp_path, 'a'*64, strategy.describe().symbols, pd.bdate_range('2026-10-05', periods=3))
    definition['market'] = 'binance_usdm'
    with pytest.raises(ValueError, match='Binance funding/grid replay is not implemented'):
        validate_definition(definition)
