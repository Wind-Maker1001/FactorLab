"""Causal rerun of the frozen 168-hour negative-funding control."""
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from factorlab.research.alpha_discovery import funding_carry_scores, signed_targets
from factorlab.research.cross_sectional_data import eligibility
from factorlab.research.strategy_stress.scenarios import apply_indicator_error


@dataclass
class FrozenFundingIntent:
    panel: object
    config: dict
    supported_parameters = frozenset({'indicator_error'})

    def __call__(self, bars, funding, parameters, *, scenario, path_id):
        changed_bars = {}
        for symbol, original in self.panel.bars.items():
            frame = original.copy(deep=True)
            if symbol not in bars:
                changed_bars[symbol] = frame
                continue
            replacement = bars[symbol]
            shared = frame.index.intersection(replacement.index)
            for column in ('open', 'high', 'low', 'close', 'volume'):
                frame.loc[shared, column] = replacement.loc[shared, column]
            # Quote-volume is an observed amount, transformed consistently with
            # the declared price scale and base-volume liquidity multiplier.
            ratio = replacement.loc[shared, 'close']/original.loc[shared, 'close']
            volume_ratio = replacement.loc[shared, 'volume']/original.loc[shared, 'volume'].replace(0, np.nan)
            frame.loc[shared, 'quote_volume'] = original.loc[shared, 'quote_volume']*ratio*volume_ratio
            changed_bars[symbol] = frame
        changed_funding = {}
        for symbol, original in self.panel.funding.items():
            if symbol not in funding:
                changed_funding[symbol] = original.copy(deep=True)
                continue
            modified = funding[symbol]
            prefix = original.loc[original.timestamp < modified.timestamp.min()]
            changed_funding[symbol] = pd.concat([prefix, modified], ignore_index=True)
        panel = replace(self.panel, bars=changed_bars, funding=changed_funding)
        allowed = eligibility(panel, **self.config['universe'])
        scores = funding_carry_scores(panel, allowed)
        if parameters:
            for component in parameters:
                if component.kind != 'indicator_error':
                    raise ValueError('frozen funding control exposes indicator_error only; no alternate lookback or threshold interface')
                scores = apply_indicator_error(scores, component, scenario=scenario,
                                               path_id=path_id, key='negative_funding_sum_168')
        decisions = allowed.index[allowed.index.hour == self.config['decision_hour_utc']]
        scores = scores.rank(axis=1, pct=True).reindex(index=decisions, columns=list(bars))
        scores = scores.where(scores.notna().sum(axis=1).ge(self.config['minimum_assets']), axis=0)
        unused = pd.DataFrame(np.nan, index=scores.index, columns=scores.columns)
        return signed_targets(scores, unused, unused, self.config['portfolio'])
