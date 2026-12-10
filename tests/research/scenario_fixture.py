"""Explicit synthetic scenario assumptions for transactional account regressions."""
from factorlab.backtest.scenario import ScenarioValuation
SYMBOL = '009991.SZ'
FUND_NOTICE_SHA256 = 'a' * 64

def definitions():
    common = dict(symbol=SYMBOL, start='2051-05-19', end_exclusive='2051-06-15')
    return [
        ScenarioValuation('LAST_CLOSE_CARRY_SENSITIVITY', mark=.40,
            source='Human-defined sensitivity to last observed 2051-05-18 close; not fair value', **common),
        ScenarioValuation('EXTERNAL_FUND_MARK_SENSITIVITY_HINDSIGHT', mark=.11, hindsight=True,
            source_document_sha256=FUND_NOTICE_SHA256,
            source='Penghua non-ETF fund notice published 2051-05-20; counterfactual May 19 close', **common),
        ScenarioValuation('EXTERNAL_FUND_MARK_SENSITIVITY_PUBLICATION_BOUNDED', mark=.11,
            public_after='2051-05-20', before_public_mark=.40, source_document_sha256=FUND_NOTICE_SHA256,
            source='Penghua notice date precision: usable after May 20 end-of-day; prior .40 is a separate assumption', **common),
        ScenarioValuation('ZERO_MARK_STRESS', mark=0.,
            source='Human-defined book-value stress, not cancellation, sale or settlement', **common),
    ]


