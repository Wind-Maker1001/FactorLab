"""Thin scenario adapters over the existing independent and Paper replay engines."""
from dataclasses import dataclass, replace
from pathlib import Path
from decimal import Decimal

import pandas as pd

from .scenarios import Scenario, transform_ohlcv

_MARKET = frozenset({'jump', 'volatility', 'news_candle', 'liquidity', 'basis'})
_PARAMETERS = frozenset({'lookback', 'threshold', 'parameter_mapping', 'indicator_error'})


@dataclass(frozen=True)
class ReplayResult:
    native: object
    daily: pd.DataFrame
    receipts: pd.DataFrame
    initial_capital: float
    diagnostics: object = None

    @property
    def fills(self):
        return self.receipts


def _market(frames, scenario, path_id):
    components = tuple(c for c in scenario.components if c.kind in _MARKET)
    if not components:
        return {key: frame.copy(deep=True) for key, frame in frames.items()}
    return transform_ohlcv(frames, replace(scenario, components=components), path_id=path_id)


def _controls(scenario, execution, mapping):
    controls = dict(execution)
    for component in scenario.components:
        if component.kind not in mapping:
            continue
        key, default, native_unit = mapping[component.kind]
        value = component.value
        if component.unit == 'multiplier':
            base = controls.get(key, default)
            value = Decimal(str(value)) * base if isinstance(base, Decimal) else value * base
        elif component.unit == 'bps' and native_unit == 'fraction':
            value /= 10000
        controls[key] = value
    return controls


def _reasons(scenario, mapping, *, parameters=False, market=True):
    supported = set(mapping) | (_MARKET if market else set()) | (_PARAMETERS if parameters else set())
    reasons = list(scenario.validate_capabilities(supported))
    if any(c.kind == 'basis' for c in scenario.components):
        reasons.append('basis: adapter has no declared Spot/Index/Mark dependence contract')
    for c in scenario.components:
        if c.kind in mapping:
            _, _, native_unit = mapping[c.kind]
            units = {'multiplier', 'bps'} if c.kind in {'fees', 'slippage'} else {native_unit}
            if c.unit not in units:
                reasons.append(f'{c.kind}: native replay supports {sorted(units)}, not {c.unit}')
            if c.assets or c.start is not None or c.stop is not None or c.parameters:
                reasons.append(f'{c.kind}: native execution control is global and constant')
    return tuple(reasons)


def _require(adapter, scenario):
    reasons = adapter.validate_capabilities(scenario)
    if reasons:
        raise ValueError('; '.join(reasons))


def _daily(frame, capital, equity, returns=None):
    result = frame.copy()
    if 'date' in result:
        result = result.set_index('date')
    result['equity'] = result[equity]
    result['net_return'] = (result[returns] if returns else
                            result.equity.pct_change().fillna(result.equity.iloc[0] / capital - 1))
    result['return'] = result['net_return']
    result.index = pd.DatetimeIndex(result.index).normalize()
    return result


class IndependentReplayAdapter:
    """Rebuild the frozen signal provider on each transformed market panel."""

    _mapping = {'fees': ('fee_rate', .001, 'fraction'),
                'slippage': ('slippage_bps', 0., 'bps'),
                'delay': ('execution_delay_days', 0, 'bars'),
                'capacity': ('volume_cap_ratio', .001, 'fraction'),
                'fill': ('fill_ratio', 1., 'fraction')}

    def __init__(self, market, version, *, package_dir, start, end,
                 window_name='stress', execution=None, provider_options=None,
                 provider_factory=None):
        self.market, self.version = market, version
        self.package_dir = Path(package_dir)
        self.start, self.end, self.window_name = start, end, window_name
        self.execution = dict(execution or {})
        self.provider_options = dict(provider_options or {})
        self.provider_factory = provider_factory

    def validate_capabilities(self, scenario):
        reasons = list(_reasons(scenario, self._mapping, parameters=self.provider_factory is not None))
        supported = getattr(self.provider_factory, 'supported_parameters', frozenset())
        reasons.extend(f'{c.kind}: frozen signal factory exposes no such parameter'
                       for c in scenario.components if c.kind in _PARAMETERS and c.kind not in supported)
        return tuple(reasons)

    def replay(self, scenario=Scenario(), *, path_id=0):
        from factorlab.research.external_validation.replay import (
            FactorLabIndependentBacktester, build_signal_provider)
        _require(self, scenario)
        frames = {s: pd.DataFrame({'open': self.market.opening[s], 'high': self.market.high[s],
                    'low': self.market.low[s], 'close': self.market.close[s],
                    'volume': self.market.volume[s]}) for s in self.market.tickers}
        frames = _market(frames, scenario, path_id)
        market = replace(self.market, **{field: pd.DataFrame({s: f[column] for s, f in frames.items()})
                         for field, column in [('opening', 'open'), ('high', 'high'), ('low', 'low'),
                                               ('close', 'close'), ('volume', 'volume')]})
        parameters = tuple(c for c in scenario.components if c.kind in _PARAMETERS)
        provider = (self.provider_factory(market, parameters) if self.provider_factory else
                    build_signal_provider(self.version, market, package_dir=self.package_dir,
                                          **self.provider_options))
        execution = _controls(scenario, self.execution, self._mapping)
        native = FactorLabIndependentBacktester(**execution).run(provider, market,
            window_name=self.window_name, start=self.start, end=self.end, output_level='full')
        fills = native.fills.copy()
        fills['notional'] = fills['turnover']
        fills.index = pd.DatetimeIndex(pd.to_datetime(fills['date'])).normalize()
        capital = execution.get('initial_capital', 300000.)
        summary = native.summary
        diagnostics = dict(fill_rate=summary['fills']/summary['orders'] if summary['orders'] else float('nan'),
            fill_rate_definition='orders with a fill / submitted orders',
            account_status=summary['status'], funding=summary['funding'],
            slippage=summary['slippage_usd'], accounting_audit=native.accounting_audit)
        return ReplayResult(native, _daily(native.daily, capital, 'nav', 'net_daily'), fills,
                            capital, diagnostics)


class GridReplayAdapter:
    """Fresh GridExecution/Paper account using the native experiment runner."""

    _mapping = {'fees': ('fee_rate', 0., 'fraction'),
                'slippage': ('slippage', 0., 'fraction'),
                'capacity': ('participation', 1., 'fraction')}

    def __init__(self, bars, config, rules, *, execution, budget_schedule=None, seed_prices=None):
        self.bars = [dict(bar) for bar in bars]
        self.config, self.rules, self.execution = config, rules, dict(execution)
        self.budget_schedule, self.seed_prices = budget_schedule, seed_prices

    def validate_capabilities(self, scenario):
        close_only = self.execution.get('scenario') == 'CLOSE_ONLY_SCENARIO'
        reasons = list(_reasons(scenario, self._mapping,
                                market=not close_only and self.budget_schedule is None))
        if close_only and any(c.kind == 'capacity' for c in scenario.components):
            reasons.append('capacity: close-only Grid has synthetic capacity, not observed volume participation')
        return tuple(reasons)

    def replay(self, scenario=Scenario(), *, path_id=0):
        from factorlab.experiments.grid_paper import run_experiment
        _require(self, scenario)
        bars = [dict(bar) for bar in self.bars]
        if any(c.kind in _MARKET for c in scenario.components):
            frame = pd.DataFrame(bars)
            frame.index = pd.DatetimeIndex(pd.to_datetime(frame.time))
            if 'open' not in frame:
                frame['open'] = frame['close']
            transformed = _market({self.execution.get('instrument_id', 'GRID'): frame}, scenario, path_id)
            frame = next(iter(transformed.values()))
            for bar, (_, row) in zip(bars, frame.iterrows()):
                for key in ('open', 'high', 'low', 'close', 'volume'):
                    bar[key] = row[key]
                bar['price'] = row['close']
                # Grid's observation contract uses whole base units, matching
                # the historical R10 loader; rounding cannot increase capacity.
                bar['volume'] = int(row['volume'])
        execution = _controls(scenario, self.execution, self._mapping)
        execution.update(in_memory_store=True, return_artifacts=True)
        if self.budget_schedule is not None:
            from factorlab.experiments.grid_regime_budget import make_schedule_budget_factory
            execution['grid_factory'] = make_schedule_budget_factory(
                self.budget_schedule, self.seed_prices, research_event_journal=True)
        _, artifacts = run_experiment(None, bars=bars, config=self.config, rules=self.rules, **execution)
        native = artifacts['result']
        fills = artifacts['ledger'].copy().rename(columns={'trade_notional': 'notional', 'slippage': 'slippage_cost'})
        fills.index = pd.DatetimeIndex(pd.to_datetime(fills['execution_date'])).normalize()
        capital = float(execution['capital'])
        daily = _daily(artifacts['daily'], capital, 'equity', 'strategy_return')
        if execution.get('interval') == '1h':
            daily = daily.groupby(daily.index.normalize()).last()
            daily['net_return'] = daily.equity.pct_change().fillna(daily.equity.iloc[0] / capital - 1)
            daily['return'] = daily['net_return']
        orders = native['orders']
        filled_orders = sum(order['cumulative_filled_quantity'] > 0 for order in orders.values())
        diagnostics = dict(fill_rate=filled_orders/len(orders) if orders else float('nan'),
            fill_rate_definition='orders with a fill / submitted orders',
            risk_trigger_count=native['totals']['risk_triggers'],
            account_status=native['final'].get('state'), lifecycle=native['lifecycle'],
            funding=native['funding'], residual_inventory=native['final']['inventory'])
        return ReplayResult((native, artifacts), daily, fills, capital, diagnostics)


class FundingCarryReplayAdapter:
    """Replay signed carry intent through the existing prefunded-wallet engine.

    intent_factory(bars, funding, parameter_components, scenario=..., path_id=...)
    returns a fresh target schedule. Supplying realized weights instead requires fixed_intent estimand.
    """

    _mapping = {'fees': ('fee_rate', .0005, 'fraction'),
                'slippage': ('slippage_bps', 3., 'bps'),
                'delay': ('delay_bars', 0, 'bars'),
                'capacity': ('participation', .01, 'fraction'),
                'fill': ('fill_ratio', 1., 'fraction')}

    def __init__(self, bars, weights, funding, rules, *, start, end,
                 execution=None, intent_factory=None, estimand='strategy'):
        if estimand not in {'strategy', 'fixed_intent'}:
            raise ValueError('estimand must be strategy or fixed_intent')
        if estimand == 'strategy' and intent_factory is None:
            raise ValueError('strategy estimand requires intent_factory; use fixed_intent for frozen weights')
        self.bars, self.weights, self.funding, self.rules = bars, weights, funding, rules
        self.start, self.end = start, end
        self.execution = dict(execution or {})
        self.intent_factory, self.estimand = intent_factory, estimand

    def validate_capabilities(self, scenario):
        filtered = replace(scenario, components=tuple(c for c in scenario.components if c.kind != 'funding'))
        reasons = list(_reasons(filtered, self._mapping, parameters=self.intent_factory is not None))
        supported_parameters = getattr(self.intent_factory, 'supported_parameters', frozenset())
        reasons.extend(f'{c.kind}: frozen signal factory exposes no such parameter'
                       for c in scenario.components if c.kind in _PARAMETERS and c.kind not in supported_parameters)
        for c in scenario.components:
            if c.kind == 'funding' and c.unit not in {'rate_per_event', 'multiplier'}:
                reasons.append('funding: supports rate_per_event or multiplier only')
        return tuple(reasons)

    def replay(self, scenario=Scenario(), *, path_id=0):
        from factorlab.research.multi_mechanism_execution import replay
        _require(self, scenario)
        bars = _market(self.bars, scenario, path_id)
        funding = {s: f.copy(deep=True) for s, f in self.funding.items()}
        for symbol, events in funding.items():
            if not events.empty and any(c.kind in _MARKET - {'liquidity'} for c in scenario.components):
                timestamps = pd.DatetimeIndex(pd.to_datetime(events.timestamp, utc=True))
                original = self.bars[symbol]['close']
                changed = bars[symbol]['close']
                ratios = (changed / original).reindex(timestamps, method='ffill').to_numpy()
                ratios[timestamps < original.index[0]] = 1.
                events['mark'] = events['mark'].to_numpy() * ratios
            for c in scenario.components:
                if c.kind != 'funding' or c.assets and symbol not in c.assets:
                    continue
                calendar = bars[symbol].index
                params = dict(c.parameters)
                unknown = set(params) - {'start_time', 'stop_time'}
                if unknown:
                    raise ValueError(f'funding: unsupported parameters {sorted(unknown)}')
                left = calendar[0] if c.start is None else calendar[c.start]
                right = None if c.stop is None or c.stop == len(calendar) else calendar[c.stop]
                if 'start_time' in params:
                    if c.start is not None:
                        raise ValueError('choose positional or timestamp funding bounds, not both')
                    left = pd.Timestamp(params['start_time'])
                if 'stop_time' in params:
                    if c.stop is not None:
                        raise ValueError('choose positional or timestamp funding bounds, not both')
                    right = pd.Timestamp(params['stop_time'])
                selected = events.timestamp >= left
                if right is not None:
                    selected &= events.timestamp < right
                selection = events.index[selected]
                if c.unit == 'multiplier':
                    events.loc[selection, 'rate'] *= c.value
                else:
                    events.loc[selection, 'rate'] += c.value
        parameters = tuple(c for c in scenario.components if c.kind in _PARAMETERS)
        weights = self.intent_factory(bars, funding, parameters, scenario=scenario, path_id=path_id) if self.intent_factory else self.weights.copy(deep=True)
        execution = _controls(scenario, self.execution, self._mapping)
        execution['output_level'] = 'full'
        native = replay(bars, weights, funding, self.rules, self.start, self.end, **execution)
        fills = native['fills'].copy().rename(columns={'slippage_usdt': 'slippage_cost'})
        if not fills.empty:
            fills['notional'] = fills.quantity.abs() * fills.price
        else:
            fills['notional'] = pd.Series(dtype=float)
        receipt_days = pd.DatetimeIndex(pd.to_datetime(fills['timestamp'], utc=True)).normalize()
        # Native terminal settlement is included in the last bar's NAV even
        # when its cash-flow timestamp is the following midnight.
        terminal_day = pd.Timestamp(native['daily'].index[-1]).normalize()
        fills.index = receipt_days.where(receipt_days <= terminal_day, terminal_day)
        capital = execution.get('capital', 10000.)
        summary = native['summary']
        attempts = summary['trades'] + summary['rejected_orders']
        risk = fills.reason.isin(['collateral_exit', 'buffer_reduction'])
        diagnostics = dict(fill_rate=summary['trades']/attempts if attempts else float('nan'),
            fill_rate_definition='filled execution attempts / filled plus rejected execution attempts',
            risk_exit_count=int(risk.sum()), risk_exit_notional=float(fills.loc[risk, 'notional'].sum()),
            risk_trigger_count=sum(s['phase']=='trigger' for s in native['snapshots']),
            account_status=summary['status'], terminal=native['terminal'],
            residual_inventory=native['residuals'], funding=summary['funding'],
            native_summary=summary)
        return ReplayResult(native, _daily(native['daily'], capital, 'equity', 'return'),
                            fills, capital, diagnostics)
