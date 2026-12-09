"""Field-scoped evidence consumption, separate from observed execution prices."""

import numpy as np
import pandas as pd

from factorlab.data.market_evidence_sidecar import POLICY
from factorlab.errors import SchemaError
from factorlab.research.oos_execution_study import execution_bars as original_execution_bars
from factorlab.strategies.real_shared_portfolio import value_positions, audit_valuation_ledger


from factorlab.strategies.real_shared_portfolio import OBSERVED_ONLY


def execution_bars(bars, evidence, *, cutoff):
    """Consume only the exact ST fact; target-day execution remains unknown.

    Raw vendor status and OHLC survive unchanged. All non-target rows retain the
    original execution adapter's mapping, including its handling of unknown enums.
    """
    data = original_execution_bars(bars)
    target = data.symbol.eq('000540.SZ') & pd.to_datetime(data.date).eq(pd.Timestamp('2023-05-08'))
    if target.any():
        fact = evidence.fact('000540.SZ', '2023-05-08', 'is_st',
                             purpose='SIGNAL_STATE', cutoff=cutoff)
        data.loc[target, 'is_st'] = int(fact.candidate_value)
        data.loc[target, 'trade_status'] = np.nan
    return data
