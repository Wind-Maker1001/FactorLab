"""Explicit conditional execution qualification, separate from factor admission."""
import pandas as pd


def prepare_execution_panel(panel, start, end):
    """Retain exit histories; never manufacture a price, rule or settlement mark.

    Missing rule identities cannot be submitted to PaperBroker. Those exclusions
    are reported and cannot establish whole-universe investment performance.
    """
    grid = pd.date_range(pd.Timestamp(start), pd.Timestamp(end)-pd.Timedelta(hours=1), freq='h')
    bars, funding, rules, qualification = {}, {}, {}, []
    for symbol, frame in panel.bars.items():
        contract = panel.metadata[symbol]['contract']
        positive = frame.volume.gt(0) & frame.close.notna()
        observed = frame.index[positive]
        events = panel.funding[symbol]
        postexit = events.timestamp.gt(observed.max()+pd.Timedelta(hours=1)) if len(observed) else events.timestamp.notna()
        row = dict(symbol=symbol, conditional_current_rules=True,
                   last_positive_volume_open=observed.max().isoformat() if len(observed) else None,
                   post_observed_trading_funding_events=int(postexit.sum()),
                   status='CONDITIONAL_EXECUTABLE' if contract else 'NO_EXECUTION_RULE_IDENTITY',
                   terminal_exit_evidence_complete=False)
        qualification.append(row)
        if contract is None:
            continue
        filters = {item['filterType']: item for item in contract['filters']}
        lot = filters['MARKET_LOT_SIZE']
        rules[symbol] = dict(stepSize=lot['stepSize'], minQty=lot['minQty'],
            minNotional=filters['MIN_NOTIONAL']['notional'], tickSize=filters['PRICE_FILTER']['tickSize'])
        # Bars with observed zero trading volume are retained as observations,
        # not executable liquidity. Their allowance remains exactly zero.
        bars[symbol] = frame.reindex(grid)[['open', 'high', 'low', 'close', 'volume']]
        in_window = events.timestamp.ge(grid[0]) & events.timestamp.le(pd.Timestamp(end))
        missing_marks = events.loc[in_window, 'mark'].isna()
        row['missing_replay_settlement_marks'] = int(missing_marks.sum())
        if missing_marks.any():
            row['status'] = 'MISSING_SETTLEMENT_MARK'
        if postexit.loc[in_window].any():
            row['status'] = 'UNRESOLVED_EXIT_FUNDING_IDENTITY'
        # Unresolved records stay present: the economic runner must reject or
        # report the affected path rather than silently deleting funding costs.
        preceding = events.loc[events.timestamp.lt(grid[0])].tail(1)
        funding[symbol] = pd.concat([preceding, events.loc[in_window]]).copy()
    return bars, funding, rules, qualification
