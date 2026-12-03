"""Bounded event-driven execution of the frozen negative-funding control."""
from copy import deepcopy
from decimal import Decimal
import hashlib
import json

import numpy as np
import pandas as pd

from factorlab.research.alpha_discovery import funding_carry_scores, signed_targets
from factorlab.research.cross_sectional_data import ResearchPanel, eligibility
from factorlab.strategies.protocol import DecisionV2, StrategySpecV2


CONFIG_SHA256 = '3657bd4f9aee2e6fab0cee3770380e2d88feb27b3f9e67b765c3c29ff664c0d6'


def _time(value):
    return pd.Timestamp(value).tz_convert('UTC')


class FundingCarryStrategy:
    def __init__(self, account_id, research_config, strategy_version='1', executable_symbols=None,
                 execution_budget_usdt=None):
        encoded = json.dumps(research_config, sort_keys=True, separators=(',', ':')).encode()
        if hashlib.sha256(encoded).hexdigest() != CONFIG_SHA256:
            raise ValueError('funding carry requires the frozen P14-04 configuration')
        self.config = deepcopy(research_config)
        self.executable_symbols = (list(self.config['data']['symbols']) if executable_symbols is None
                                   else list(executable_symbols))
        if not set(self.executable_symbols) <= set(self.config['data']['symbols']):
            raise ValueError('execution symbols must belong to the fixed research universe')
        budget = Decimal(str(self.config['portfolio']['capital_usdt']
                             if execution_budget_usdt is None else execution_budget_usdt))
        if not budget.is_finite() or budget <= 0:
            raise ValueError('execution budget must be finite and positive')
        self.spec = StrategySpecV2(
            strategy_id='negative_funding_sum_168', version=strategy_version,
            market='BINANCE_USDM', account_id=account_id,
            symbols=list(self.executable_symbols), decision_kind='target_weights',
            data=dict(data_types=['closed_bar', 'funding_settlement'], history_limit=1,
                      historical_observations=True, warmup_bars=1440, warmup_batch_bars=24,
                      required_bar_fields=['quote_volume'],
                      historical_nullable_bar_fields=['quote_volume']),
            schedule=dict(kind='interval', interval_seconds=3600),
            state=dict(version='1', migration='preserve', from_versions=[]),
            capital=dict(currency='USDT', requested=budget),
            execution=dict(order_types=['MARKET'], time_in_force=['GTC'], shorting=True,
                           fractional_quantities=True, reduce_only=False))

    def describe(self):
        return self.spec

    def migrate_state(self, state, from_version):
        if from_version != '1':
            raise ValueError('unsupported funding carry state version')
        return state

    def decide(self, event, state):
        now = _time(event['event_time'])
        next_state = deepcopy(state) if state else dict(
            config_sha256=CONFIG_SHA256, executable_symbols=self.executable_symbols,
            bars={}, funding={}, portfolio={}, last_decision=None)
        if (next_state['config_sha256'] != CONFIG_SHA256
                or next_state['executable_symbols'] != self.executable_symbols):
            raise ValueError('funding carry state configuration changed')
        cutoff = now - pd.Timedelta(hours=1440)
        cutoff_key = cutoff.isoformat()
        for symbol in self.config['data']['symbols']:
            context = event['symbols'].get(symbol, {})
            history = context.get('history', {})
            bars = next_state['bars'].setdefault(symbol, {})
            for observation in history.get('closed_bar', []):
                effective, observed = _time(observation['effective_at']), _time(observation['observed_at'])
                if observed > now or effective > now:
                    continue
                payload = observation['payload']
                opened = _time(payload.get('open_time', payload.get('opened_at',
                    _time(payload.get('closed_at', effective)) - pd.Timedelta(hours=1))))
                if opened < cutoff:
                    continue
                quote_volume = payload.get('quote_volume')
                bars[opened.isoformat()] = [float(payload['close']),
                    None if quote_volume is None else float(quote_volume), observed.value]
            next_state['bars'][symbol] = {key: value for key, value in bars.items() if key >= cutoff_key}
            funding = next_state['funding'].setdefault(symbol, {})
            for observation in history.get('funding_settlement', []):
                effective, observed = _time(observation['effective_at']), _time(observation['observed_at'])
                if observed > now or effective > now:
                    continue
                payload = observation['payload']
                key = payload['event_id']
                value = dict(effective_at=effective.isoformat(), observed_at=observed.isoformat(),
                             rate=float(payload['funding_rate']), mark=float(payload['mark_price']))
                if key in funding:
                    if funding[key] != value:
                        raise ValueError('settled funding identity changed')
                else:
                    funding[key] = value
            funding_cutoff = now - pd.Timedelta(hours=169)
            old = [key for key, value in funding.items()
                   if _time(value['effective_at']) < funding_cutoff]
            predecessor = max(old, key=lambda key: _time(funding[key]['effective_at'])) if old else None
            next_state['funding'][symbol] = {key: value for key, value in funding.items()
                if key not in old or key == predecessor}
        if event.get('historical') or event['data_type'] != 'closed_bar':
            return DecisionV2('target_weights', state=next_state)
        decision = now.floor('h') - pd.Timedelta(hours=1)
        if decision.hour != self.config['decision_hour_utc'] or (
                next_state['last_decision'] is not None and decision <= _time(next_state['last_decision'])):
            return DecisionV2('target_weights', state=next_state)
        index = pd.date_range(decision-pd.Timedelta(hours=1439), decision, freq='h')
        bars, funding = {}, {}
        for symbol in self.config['data']['symbols']:
            records = {_time(key): value[:2] for key, value in next_state['bars'][symbol].items()
                       if pd.Timestamp(value[2], tz='UTC') <= now}
            frame = pd.DataFrame.from_dict(records, orient='index',
                                           columns=['close', 'quote_volume']).astype(float).reindex(index)
            for field in ('close', 'quote_volume'):
                if field not in frame:
                    frame[field] = np.nan
            bars[symbol] = frame
            rows = [dict(timestamp=_time(value['effective_at']),
                         rate=value['rate'], mark=value['mark'])
                    for value in next_state['funding'][symbol].values()]
            funding[symbol] = pd.DataFrame(rows, columns=['timestamp', 'rate', 'mark'])
            funding[symbol]['timestamp'] = pd.to_datetime(funding[symbol]['timestamp'], utc=True)
        panel = ResearchPanel(bars, funding, {}, [])
        eligible = eligibility(panel, **self.config['universe'])
        raw = funding_carry_scores(panel, eligible).iloc[[-1]]
        scores = raw.rank(axis=1, pct=True).reindex(columns=self.executable_symbols)
        if scores.notna().sum(axis=1).iloc[0] < self.config['minimum_assets']:
            scores[:] = np.nan
        unused = pd.DataFrame(np.nan, index=scores.index, columns=scores.columns)
        targets, continuation = signed_targets(scores, unused, unused, self.config['portfolio'],
            initial_state=next_state['portfolio'] or None, return_state=True)
        next_state['portfolio'] = continuation
        next_state['signal'] = dict(eligible=eligible.iloc[-1].to_dict(),
            scores={symbol: float(value) if pd.notna(value) else None
                    for symbol, value in raw.iloc[-1].items()})
        next_state['last_decision'] = decision.isoformat()
        return DecisionV2('target_weights', targets=(
            {symbol: Decimal(str(value)) for symbol, value in
             targets.iloc[-1].reindex(self.spec.symbols, fill_value=0.).items()}
            if len(targets) else {}), state=next_state)
