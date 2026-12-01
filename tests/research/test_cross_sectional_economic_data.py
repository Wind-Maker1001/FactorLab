import pandas as pd

from factorlab.research.cross_sectional_data import ResearchPanel
from factorlab.research.cross_sectional_economic_data import prepare_execution_panel


def test_unresolved_exit_funding_is_retained_and_missing_rules_are_explicit():
    index = pd.date_range('2024-01-01', periods=5, freq='h', tz='UTC')
    frame = pd.DataFrame(dict(open=100., high=100., low=100., close=100., volume=[1, 1, 0, 0, 0]), index=index)
    events = pd.DataFrame(dict(timestamp=[index[-1]], rate=[.01], mark=[100.]))
    contract = dict(filters=[dict(filterType='MARKET_LOT_SIZE', stepSize='.01', minQty='.01'),
        dict(filterType='PRICE_FILTER', tickSize='.01'), dict(filterType='MIN_NOTIONAL', notional='1')])
    panel = ResearchPanel(dict(A=frame, B=frame), dict(A=events, B=events),
        dict(A=dict(contract=contract), B=dict(contract=None)), [])
    bars, funding, rules, rows = prepare_execution_panel(panel, index[0], index[-1]+pd.Timedelta(hours=1))
    assert rows[0]['status'] == 'UNRESOLVED_EXIT_FUNDING_IDENTITY'
    assert rows[0]['post_observed_trading_funding_events'] == 1
    assert len(funding['A']) == 1
    assert bars['A'].volume.iloc[-1] == 0
    assert rows[1]['status'] == 'NO_EXECUTION_RULE_IDENTITY'
    assert 'B' not in rules
