"""Translate private research signal callables into decision-only V2 intents."""
from __future__ import annotations

from decimal import Decimal
from importlib import import_module
from pathlib import Path
import sys

import pandas as pd

from .protocol import DecisionV2, StrategySpecV2


class ResearchSignalStrategy:
    """Adapt adjusted-share signals without replacing their order selection rules.

    The callable and its configuration are supplied by an installed private package.
    Import hooks and legacy absolute imports remain inside LoadedStrategy's worker.

    ``context.signal_allocation`` supplies the previous-close account when it
    differs from the execution-time ``allocation``. ``context.factors`` converts
    adjusted shares to signal-time raw shares; ``execution_quantity_ratios``
    maps official symbols to explicit intervening split ratios, not total-return
    adjustment changes. Omitted fields preserve the single-basis contract.
    """

    def __init__(self, account_id, capital, configuration, signal_module,
                 signal_function='calculate_signal'):
        self.account_id = account_id
        self.capital = Decimal(str(capital))
        self.configuration = configuration
        self.signal_module = signal_module
        self.signal_function = signal_function
        interface = configuration.get('signal_interface', 'orders_callable')
        if interface not in {'orders_callable', 'sleeve_signal'}:
            raise ValueError('unsupported signal interface')
        if interface == 'sleeve_signal':
            if not isinstance(configuration['signal_parameters'], dict):
                raise ValueError('signal_parameters must be a constructor parameter mapping')
            if not isinstance(configuration['order_conversion'], dict):
                raise ValueError('order_conversion must declare the parent order policy')
        columns = configuration['input_columns']
        trades = configuration['trade_symbols']
        mapping = configuration['symbol_mapping']
        if (len(set(columns)) != len(columns) or not set(trades) <= set(columns)
                or set(mapping) != set(columns) or len(set(mapping.values())) != len(mapping)):
            raise ValueError('input columns require a bijective asset mapping and separate trading subset')

    def describe(self):
        cfg = self.configuration
        mapping = cfg['symbol_mapping']
        references = {
            mapping[s]: {'closed_bar': dict(source=cfg['reference_source'],
                history_limit=cfg['history_limit'], price_basis='yahoo_ratio', interval_seconds=86400)}
            for s in cfg['input_columns'] if s not in cfg['trade_symbols']
        }
        data = dict(data_types=['closed_bar', 'quote'], history_limit=cfg['history_limit'],
                    historical_observations=False, adjustment_basis='yahoo_ratio',
                    benchmark_series=cfg['benchmark_series'], references=references,
                    allow_partial_symbol_history=[mapping[s] for s in cfg.get('partial_history_symbols', [])],
                    allocation_fields=['cash', 'positions', 'margin_call', 'nav_adjustment'])
        if 'feed' in cfg:
            data['feed'] = cfg['feed']
        return StrategySpecV2(
            strategy_id=cfg['strategy_id'], version=cfg['version'], market='ALPACA_US_EQUITY',
            account_id=self.account_id, symbols=[mapping[s] for s in cfg['trade_symbols']],
            decision_kind='quantity_deltas', data=data,
            schedule=dict(kind='calendar', calendar_id='alpaca', timezone='America/New_York', event='session_open'),
            state=dict(version=cfg['state_version'], migration='preserve', from_versions=[]),
            capital=dict(currency='USD', requested=self.capital), execution=dict(cfg['execution']),
        )

    def _signal(self):
        # Discovery must not execute private imports or install process-global shims.
        root, separator, _ = self.signal_module.partition('.private_signal.')
        if separator:
            package = sys.modules[root]
            private_root = Path(next(iter(package.__path__))) / 'private_signal'
            module_parent = private_root.joinpath(*self.signal_module.split('.private_signal.', 1)[1].split('.')[:-1])
            sys.path[:0] = [str(private_root), str(module_parent)]
        return getattr(import_module(self.signal_module), self.signal_function)

    def calculate_signal(self, close, volume, opening, benchmark, holdings, nav,
                         checkpoint, signal_date, execution):
        """Evaluate adjusted-basis inputs before the shared raw-intent conversion.

        Specialized composition adapters may override this boundary, returning
        the same ordered-instruction result as an orders callable.
        """
        cfg = self.configuration
        entry = self._signal()
        interface = cfg.get('signal_interface', 'orders_callable')
        if interface == 'orders_callable':
            return entry(cfg['version'], cfg['branch'], close, volume, opening, benchmark,
                         holdings, nav, checkpoint, signal_date, execution)
        if interface != 'sleeve_signal':
            raise ValueError('unsupported signal interface')
        from .signal_orders import target_weights_to_orders

        signal = entry(cfg['version'], close, volume, benchmark,
                       **cfg['signal_parameters'])
        result = signal.calculate(signal_date, execution, holdings, nav,
                                  checkpoint['peak'], checkpoint['margin_call'], checkpoint)
        weights = result['target_weights']
        if weights is not None:
            from math import isfinite

            if set(weights) != set(cfg['trade_symbols']):
                raise ValueError('sleeve targets must cover the declared trading pool')
            if not all(isfinite(value) for value in weights.values()):
                raise ValueError('sleeve targets must be finite')
        orders = target_weights_to_orders(
            target_weights=weights, symbols=cfg['trade_symbols'],
            close=close.loc[signal_date], volume=volume.loc[signal_date],
            quantities=holdings, nav=nav, **cfg['order_conversion'])
        return dict(result, orders=orders,
                    execution_time=result['target_execution_time'],
                    state=dict(result['state'], peak=checkpoint['peak'],
                               margin_call=checkpoint['margin_call']))

    def decide(self, event, state):
        from factorlab.integrations.alpaca.market_data.sessions import AlpacaSessionCalendar

        cfg = self.configuration
        context = event['context']
        calendar = AlpacaSessionCalendar(context['calendar'], coverage_start=context['coverage_start'],
                                         coverage_end=context['coverage_end'])
        execution = pd.Timestamp(context['execution_session']).normalize()
        sessions = calendar.schedule.index
        if execution not in sessions:
            raise ValueError('execution date is not an exchange session')
        signal_date = sessions[sessions < execution][-1]
        cutoff = pd.Timestamp(calendar.at(signal_date, 'close'))
        event_time = pd.Timestamp(event['event_time'])
        mapping = cfg['symbol_mapping']
        frames = {name: {} for name in ('close', 'volume', 'open')}
        for symbol in cfg['input_columns']:
            official = mapping[symbol]
            envelope = event['symbols'][official] if symbol in cfg['trade_symbols'] else event['references'][official]
            rows = envelope['history']['closed_bar']
            values = {name: {} for name in frames}
            for row in rows:
                effective = pd.Timestamp(row['effective_at'])
                observed = pd.Timestamp(row['observed_at'])
                if effective > cutoff or effective > observed or observed > event_time:
                    raise ValueError('noncausal signal observation')
                payload = row['payload']
                day = pd.Timestamp(payload['session']).normalize()
                for name in frames:
                    value = payload['adjusted_' + name]
                    values[name][day] = float('nan') if value is None else float(value)
            for name in frames:
                frames[name][symbol] = pd.Series(values[name], dtype=float)
        close, volume, opening = [pd.DataFrame(frames[name]).sort_index() for name in frames]
        if close.index[-1] != signal_date:
            raise ValueError('history must end on the previous exchange session')
        if len(close) < cfg['history_limit']:
            raise ValueError('insufficient declared signal history')
        benchmark = context['benchmark'][cfg['benchmark_series']]
        if benchmark['series_id'] != cfg['benchmark_series']:
            raise ValueError('benchmark identity differs from declaration')
        index_values = {}
        for row in benchmark['history']:
            effective, observed = pd.Timestamp(row['effective_at']), pd.Timestamp(row['observed_at'])
            if effective > cutoff or effective > observed or observed > event_time:
                raise ValueError('noncausal benchmark observation')
            index_values[pd.Timestamp(row['payload']['session']).normalize()] = float(row['payload']['close'])
        index = pd.Series(index_values).reindex(close.index)
        if index.isna().any():
            raise ValueError('incomplete declared benchmark')

        allocation = event['allocation']
        signal_allocation = context.get('signal_allocation', allocation)
        quantity_ratios = context.get('execution_quantity_ratios', {})
        factors = {s: Decimal(str(context['factors'][mapping[s]])) for s in cfg['trade_symbols']}
        execution_factors = {s: factors[s] * Decimal(str(quantity_ratios.get(mapping[s], 1)))
                             for s in cfg['trade_symbols']}
        if any(not f.is_finite() or f <= 0 for f in execution_factors.values()):
            raise ValueError('finite positive execution quantity ratios required')
        if any(not f.is_finite() or f <= 0 for f in factors.values()):
            raise ValueError('finite positive adjustment factors required')
        positions = signal_allocation['positions']
        if set(positions) - {mapping[s] for s in cfg['trade_symbols']}:
            raise ValueError('allocation contains positions outside declared trading pool')
        holdings = {s: float(Decimal(str(positions.get(mapping[s], 0))) / factors[s])
                    for s in cfg['trade_symbols']}
        nav = Decimal(str(signal_allocation['cash'])) + Decimal(str(signal_allocation['nav_adjustment'])) + sum(
            Decimal(str(holdings[s])) * Decimal(str(close.at[signal_date, s]))
            for s in cfg['trade_symbols'] if holdings[s] != 0)
        checkpoint = dict(state.get('checkpoint', {}))
        checkpoint['peak'] = max(float(nav), checkpoint.get('peak', float(nav)))
        checkpoint['margin_call'] = bool(signal_allocation['margin_call'])
        result = self.calculate_signal(close, volume, opening, index, holdings, float(nav),
                                 checkpoint, signal_date, execution)
        if (pd.Timestamp(result['signal_time']) != signal_date
                or pd.Timestamp(result['execution_time']) != execution):
            raise ValueError('signal callable returned different session dates')
        deltas = {}
        adjusted_deltas = {}
        for order in result['orders']:
            symbol = order['ticker']
            if symbol not in cfg['trade_symbols'] or order['direction'] not in {'BUY', 'SELL'}:
                raise ValueError('signal order outside declared trading pool or direction')
            quantity = Decimal(str(order['amount']))
            if not quantity.is_finite() or quantity <= 0:
                raise ValueError('signal order must have finite positive quantity')
            official = mapping[symbol]
            adjusted = quantity * (1 if order['direction'] == 'BUY' else -1)
            adjusted_deltas[symbol] = adjusted_deltas.get(symbol, Decimal(0)) + adjusted
            deltas[official] = deltas.get(official, Decimal(0)) + adjusted * execution_factors[symbol]
        for symbol, adjusted in adjusted_deltas.items():
            if (result['target_weights'] is not None
                    and result['target_weights'].get(symbol) == 0
                    and adjusted == -Decimal(str(holdings[symbol]))):
                deltas[mapping[symbol]] = -Decimal(str(allocation['positions'].get(mapping[symbol], 0)))
        if 'raw_quantity_step' in cfg:
            from decimal import ROUND_DOWN

            step = Decimal(cfg['raw_quantity_step'])
            if not step.is_finite() or step <= 0:
                raise ValueError('finite positive deployment quantity step required')
            deltas = {symbol: (quantity / step).to_integral_value(rounding=ROUND_DOWN) * step
                      for symbol, quantity in deltas.items()}
        if result['target_weights'] is None and deltas:
            raise ValueError('nondecision signal cannot contain orders')
        return DecisionV2('quantity_deltas', targets=deltas, state=dict(
            checkpoint=result['state'], last_signal=dict(target_weights=result['target_weights'],
                orders=result['orders'], market_state=result['market_state'],
                signal_time=signal_date.isoformat(), execution_time=execution.isoformat())),
            order_sequence=tuple(deltas))
