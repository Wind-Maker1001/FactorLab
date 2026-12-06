"""Accounting ratios and domain-restricted Altman Z, never calibrated PD."""
from __future__ import annotations

import numpy as np
import pandas as pd


RATIOS = {
    'current_ratio': ('current_assets', 'current_liabilities'),
    'liabilities_to_assets': ('total_liabilities', 'total_assets'),
    'ebit_to_assets': ('ebit', 'total_assets'),
    'interest_coverage': ('ebit', 'interest_expense'),
    'working_capital_to_assets': ('working_capital', 'total_assets'),
    'retained_earnings_to_assets': ('retained_earnings', 'total_assets'),
    'market_equity_to_liabilities': ('market_equity', 'total_liabilities'),
    'sales_to_assets': ('sales', 'total_assets'),
}


def analyze_financials(data, *, columns, model=None, units, domain=None):
    """Map semantic accounting fields to frame columns in consistent currency.

    Stock inputs must describe the same balance-sheet date; flow inputs must
    cover the same annual period. Altman 1968 is restricted to publicly traded
    manufacturing corporates. Nonpositive denominators leave ratios missing.
    """
    if units != 'consistent_currency':
        raise ValueError('declare units=consistent_currency after normalizing input units')
    if model not in {None, 'altman_public_manufacturing'}:
        raise ValueError('unsupported model')
    if model and domain != 'public_manufacturing':
        raise ValueError('Altman model requires public_manufacturing domain')
    fields = {}
    for semantic, col in columns.items():
        values = pd.to_numeric(data[col], errors='raise').astype(float)
        if np.isinf(values).any():
            raise ValueError('financial inputs must not be infinite')
        fields[semantic] = values
    if 'current_assets' in fields and 'current_liabilities' in fields:
        fields['working_capital'] = fields['current_assets'] - fields['current_liabilities']
    ratios = pd.DataFrame(index=data.index)
    for name, (num, den) in RATIOS.items():
        if num in fields and den in fields:
            ratios[name] = fields[num] / fields[den].where(fields[den] > 0)
        else:
            ratios[name] = np.nan
    scores = pd.DataFrame(index=data.index)
    if model:
        weights = dict(working_capital_to_assets=1.2, retained_earnings_to_assets=1.4,
                       ebit_to_assets=3.3, market_equity_to_liabilities=0.6, sales_to_assets=1.0)
        components = ratios[list(weights)]
        scores['altman_z'] = components.mul(pd.Series(weights)).sum(axis=1, min_count=len(weights))
    complete = scores.notna().all(axis=1) if model else ratios.notna().any(axis=1)
    return dict(status='OK' if len(data) and complete.all() else 'DATA_LIMITED',
                tables=dict(ratios=ratios, scores=scores),
                metadata=dict(model=model, domain=domain, units=units,
                              score_is_PD=False, denominator_policy='positive finite denominator required',
                              required_fields=sorted({field for pair in RATIOS.values() for field in pair}),
                              input_period='same balance-sheet date and annual flow period'))
