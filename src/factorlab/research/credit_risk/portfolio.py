"""Exposure-weighted loss accounting from explicitly sourced user inputs."""
from __future__ import annotations

import numpy as np
import pandas as pd


def analyze_portfolio(data, *, issuer_col, currency, horizon_days,
                      pd_col, lgd_col, ead_col, pd_source, lgd_source,
                      ead_source, scenario_pd_cols=None, industry_col=None,
                      rating_col=None, maturity_col=None):
    """PD and LGD are fractions; EAD is nonnegative in one consistent currency.

    Scenario mappings are user scenario names to supplied PD columns; no stress
    multiplier, recovery assumption or dependence model is inferred. Currency
    declares normalized EAD units, and horizon_days declares the common baseline
    and scenario PD horizon. Optional currency/horizon_days columns must agree.
    """
    if not isinstance(currency, str) or not currency.strip():
        raise ValueError('one normalized currency required')
    if type(horizon_days) is not int or horizon_days <= 0:
        raise ValueError('one positive integer PD horizon required')
    if data[issuer_col].isna().any() or data[issuer_col].astype(str).str.strip().eq('').any():
        raise ValueError('issuer identity required for concentration')
    # Optional row declarations must agree with the common input contract.
    if 'currency' in data and not data['currency'].eq(currency).all():
        raise ValueError('mixed or undeclared row currency')
    if 'horizon_days' in data and not data['horizon_days'].eq(horizon_days).all():
        raise ValueError('mixed PD horizons')
    for source in (pd_source, lgd_source, ead_source):
        if not isinstance(source, str) or not source.strip():
            raise ValueError('explicit PD, LGD and EAD provenance required')
    scenarios = scenario_pd_cols or {}
    cols = [pd_col, lgd_col, ead_col, *scenarios.values()]
    values = data[cols].to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise ValueError('complete finite PD/LGD/EAD inputs required')
    for col in {pd_col, lgd_col, *scenarios.values()}:
        if not data[col].between(0, 1).all():
            raise ValueError('PD and LGD must be fractions in [0, 1]')
    if (data[ead_col] < 0).any():
        raise ValueError('EAD must be nonnegative')
    exposures = data.copy()
    exposures['expected_loss'] = data[pd_col] * data[lgd_col] * data[ead_col]
    total = float(data[ead_col].sum())
    issuer_ead = data.groupby(issuer_col)[ead_col].sum()
    summary = pd.DataFrame([dict(ead=total, expected_loss=float(exposures.expected_loss.sum()),
                                 issuer_hhi=float(((issuer_ead / total) ** 2).sum()) if total else np.nan)])
    concentration = []
    for kind, col in [('issuer', issuer_col), ('industry', industry_col), ('rating', rating_col), ('maturity', maturity_col)]:
        if col is not None:
            grouped = data.groupby(col, dropna=False)[ead_col].sum()
            concentration.extend(dict(dimension=kind, bucket=bucket, ead=float(ead),
                                      share=float(ead / total) if total else np.nan)
                                 for bucket, ead in grouped.items())
    scenario_rows = [dict(scenario=name, pd_column=col,
                          expected_loss=float((data[col] * data[lgd_col] * data[ead_col]).sum()))
                     for name, col in scenarios.items()]
    return dict(status='OK' if len(data) and total > 0 else 'DATA_LIMITED',
                tables=dict(exposures=exposures, summary=summary,
                            concentration=pd.DataFrame(concentration), scenarios=pd.DataFrame(scenario_rows)),
                metadata=dict(currency=currency, horizon_days=horizon_days,
                              pd_source=pd_source, lgd_source=lgd_source, ead_source=ead_source,
                              loss_measure='PD * LGD * EAD; not unexpected loss',
                              scenario_pd_columns=dict(scenarios)))
