"""Frozen regime schedules routed through the existing research accounts."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal

import numpy as np
import pandas as pd

from factorlab.experiments.grid_paper import run_experiment
from factorlab.research.multi_mechanism_execution import replay
from factorlab.research.multi_mechanism_signals import candidates, target_weights_batch
from factorlab.strategies.grid import GridConfig
from factorlab.strategies.grid_execution import GridRules
from factorlab.trading.contracts import Market


@dataclass
class AccountReplay:
    daily: pd.DataFrame
    fills: pd.DataFrame
    metrics: dict
    events: pd.DataFrame
    audit: dict | None = None


def account_metrics(daily, fills, capital, *, slippage=0., termination=None):
    """Daily net account statistics; the initial capital is a drawdown peak."""
    returns = daily['return'].to_numpy(float)
    equity = daily.equity.to_numpy(float)
    peaks = np.maximum.accumulate(np.r_[capital, equity])[1:]
    std = returns.std(ddof=1) if len(returns) > 1 else 0.
    losses = np.sort(-returns)[::-1]
    tail = .05 * len(losses)
    whole = int(tail)
    cvar = (losses[:whole].sum() + (tail - whole) * losses[whole]) / tail
    return dict(net_return=float(equity[-1] / capital - 1),
        sharpe=float(returns.mean() / std * np.sqrt(365)) if std else None,
        max_drawdown=float(np.max(1 - equity / peaks)),
        var95=float(np.quantile(-returns, .95)), cvar95=float(cvar),
        turnover=float(fills.notional.abs().sum() / capital),
        fees=float(daily.fees.iloc[-1]), funding=float(daily.funding.iloc[-1]),
        slippage=float(slippage), transaction_cost=float(daily.fees.iloc[-1] + slippage),
        average_exposure=float(daily.gross.mean()), fills=len(fills),
        terminal_equity=float(equity[-1]), days=len(daily), termination=termination)


def mapping_schedule(states, mapping):
    selected = [mapping.resolve(t, v) for t, v in zip(states.trend, states.volatility)]
    return pd.DataFrame(selected, index=states.index, columns=['candidate', 'risk'])


class RegimeReplay:
    """Caller-owned batch primitives, never shared candidate/account state."""

    def __init__(self, panel, specification, *, research_event_journal=True,
                 output_level='summary'):
        if output_level not in {'summary', 'audit'}:
            raise ValueError('unknown regime replay output level')
        self.panel, self.spec = panel, specification
        self.research_event_journal = research_event_journal
        self.output_level = output_level
        self.close = panel.field('close').loc[
            specification['folds'][0]['train'][0]:specification['folds'][-1]['test'][1]]
        if not np.isfinite(self.close.to_numpy()).all() or (self.close <= 0).any().any():
            raise ValueError('the declared common hourly study requires complete positive closes')
        definitions = {c['id']: c for c in candidates()}
        self.targets = (target_weights_batch(self.close,
            [definitions[c] for c in specification['signal_candidates']])
            if 'signal' in specification.get('engines', ['grid', 'signal']) else {})
        self.rules = {}
        for symbol in specification['symbols']:
            filters = {f['filterType']: f for f in panel.metadata[symbol]['contract']['filters']}
            self.rules[symbol] = dict(stepSize=filters['LOT_SIZE']['stepSize'],
                minQty=filters['LOT_SIZE']['minQty'], tickSize=filters['PRICE_FILTER']['tickSize'],
                minNotional=filters['MIN_NOTIONAL']['notional'])

    def run(self, kind, schedule, start, end):
        """One complete half-open interval; a schedule switch never starts an account."""
        start, end = pd.Timestamp(start), pd.Timestamp(end)
        return self._grid(schedule, start, end) if kind == 'grid' else self._signal(schedule, start, end)

    def _signal(self, schedule, start, end):
        execution = self.spec['execution']
        weights = self.targets[self.spec['signal_candidates'][0]] * 0.
        for identifier in self.spec['signal_candidates']:
            mask = schedule.candidate.eq(identifier)
            weights.loc[mask] = self.targets[identifier].loc[mask].mul(schedule.loc[mask, 'risk'], axis=0)
        cadence = execution['rebalance_hours']
        weights = weights.iloc[::cadence]
        weights = pd.concat([weights.loc[weights.index < start].iloc[-1:],
            weights.loc[(weights.index >= start) & (weights.index < end)]])
        bars = {s: f.loc[start-pd.Timedelta(hours=cadence+2):end-pd.Timedelta(hours=1)]
                for s, f in self.panel.bars.items() if s in self.spec['symbols']}
        result = replay(bars, weights, self.panel.funding, self.rules, start,
            end-pd.Timedelta(hours=1), capital=execution['capital'], fee_rate=execution['fee_rate'],
            slippage_bps=execution['slippage_bps'], participation=execution['participation'],
            output_level='standard', liquidate_terminal=False)
        daily, fills = result['daily'].copy(), result['fills'].copy()
        daily.index = daily.index.normalize()
        fills['notional'] = fills['quantity'] * fills['price']
        slip = result['summary']['slippage']
        return AccountReplay(daily, fills,
            account_metrics(daily, fills, execution['capital'], slippage=slip,
                            termination=result['metrics'].get('termination')), pd.DataFrame())

    def _grid(self, schedule, start, end):
        from factorlab.experiments.grid_regime_budget import make_schedule_budget_factory
        execution, settings = self.spec['execution'], self.spec['grid']
        symbol = self.spec['grid_symbol']
        frame = self.panel.bars[symbol]
        prior = frame.loc[frame.index < start, 'close']
        reference = float(prior.iloc[-1])
        rule = self.rules[symbol]
        unit = Decimal(rule['stepSize'])
        capital = execution['capital']
        if 'config' in settings:
            config = GridConfig(**settings['config'])
            rules = GridRules(**{key: Decimal(value) for key, value in settings['rules'].items()})
        else:
            quantity = int(capital * settings['order_capital_fraction'] / reference / float(unit))
            inventory = int(capital * settings['inventory_capital_fraction'] / reference / float(unit))
            config = GridConfig(mode='geometric', lower=reference*(1-settings['half_width']),
                upper=reference*(1+settings['half_width']), levels=settings['levels'],
                initial_price=reference, initial_cash=capital, initial_inventory=0,
                quantity=quantity, max_inventory=inventory, max_cash_committed=capital,
                max_turnover=settings['max_turnover'], max_drawdown=settings['max_drawdown'],
                breakout=settings['breakout'], fee_bps=execution['fee_rate']*10000,
                slippage_bps=execution['slippage_bps'])
            rules = GridRules(unit, unit, Decimal(rule['tickSize']),
                              Decimal(rule['minQty']), Decimal(rule['minNotional']))
        # The prior completed close is available at this observation's open.
        lagged = schedule.shift(1).loc[(schedule.index >= start) & (schedule.index < end)]
        budget = pd.DataFrame(dict(target_weight=lagged.risk,
            entry_factor=lagged.candidate.astype(float), pause_buys=False,
            state=lagged.candidate.astype(str) + '/' + lagged.risk.astype(str)), index=lagged.index)
        instances = []
        factory = make_schedule_budget_factory(budget, prior.iloc[-25:].tolist(),
                                               research_event_journal=self.research_event_journal)
        def create(*args, **kwargs):
            instance = factory(*args, **kwargs)
            instances.append(instance)
            return instance
        bars = [dict(id=f'{symbol}-{t.value}', time=t.isoformat(), price=float(r.close),
                     close=float(r.close), high=float(r.high), low=float(r.low),
                     volume=int(r.volume), completed_bar=True)
                for t, r in frame.loc[start:end-pd.Timedelta(hours=1)].iterrows()]
        funding = (self.panel.funding[symbol].rename(columns={'mark': 'mark_price'})
                   if settings.get('funding', True) else pd.DataFrame({
                       'timestamp': pd.Series(dtype='datetime64[ns, UTC]'),
                       'rate': pd.Series(dtype=float),
                       'mark_price': pd.Series(dtype=float)}))
        _, artifacts = run_experiment(None, bars=bars, config=config, rules=rules,
            capital=capital, fee_rate=execution['fee_rate'], slippage=execution['slippage_bps']/10000,
            participation=execution['participation'], market=Market.BINANCE_USDM,
            instrument_id=symbol, interval='1h', grid_factory=create, funding=funding,
            in_memory_store=True, return_artifacts=True)
        hourly = artifacts['daily'].set_index('date')
        hourly.index = pd.to_datetime(hourly.index, utc=True)
        daily = hourly.resample('D').last()[['equity', 'cash']]
        daily['fees'] = hourly.fee.resample('D').sum().cumsum()
        daily['funding'] = (hourly.funding.resample('D').sum().cumsum()
                            if settings.get('funding', True) else 0.)
        daily['gross'] = (hourly.net_exposure / hourly.equity).resample('D').mean()
        daily['return'] = daily.equity.pct_change(fill_method=None)
        daily.iloc[0, daily.columns.get_loc('return')] = daily.equity.iloc[0] / capital - 1
        fills = artifacts['ledger'].rename(columns={'trade_notional': 'notional'})
        metrics = account_metrics(daily, fills, capital, slippage=float(hourly.slippage.sum()),
                                  termination=artifacts['result']['final']['state'])
        metrics.update(grid_config=asdict(config), grid_rules={k: str(v) for k, v in asdict(rules).items()},
                       maximum_inventory=float(hourly.inventory.max()),
                       maximum_committed=float(hourly.committed.max()),
                       risk=artifacts['result']['risk'],
                       funding_events=len(artifacts['funding_events']))
        audit = ({key: artifacts[key] for key in ('daily', 'result', 'funding_ledger', 'order_events')}
                 if self.output_level == 'audit' else None)
        return AccountReplay(daily, fills, metrics, pd.DataFrame(instances[0].budget_events), audit)
