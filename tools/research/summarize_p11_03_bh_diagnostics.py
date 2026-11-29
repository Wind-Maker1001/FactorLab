"""Summarize preserved event snapshots of original BH collateral failures."""
import argparse
import json
from pathlib import Path

import pandas as pd


def summarize(source, output):
    source, output = Path(source), Path(output)
    failures = json.loads((source/'failures.json').read_text())
    records = []
    for failure in failures:
        root = source/failure['fold']/failure['case']/'original-BH'
        events = pd.read_csv(root/'snapshots.csv')
        negative = events.loc[events.available.lt(0)]
        before = events.loc[events.phase.eq('before_submit')].iloc[-1]
        first = negative.iloc[0]
        records.append(dict(**failure, first_negative_timestamp=first.timestamp,
            first_negative_phase=first.phase, first_negative_available=float(first.available),
            failed_phase=events.iloc[-1].phase, failed_timestamp=before.timestamp,
            cash=float(before.cash), entry_collateral=float(before.entry_collateral),
            pending=float(before.pending), unrealized=float(before.unrealized),
            equity=float(before.equity), fees=float(before.fees), funding=float(before.funding),
            available=float(before.available),
            initial_orders_completed=bool(events.phase.eq('after_fill').any()),
            cause='funding_depleted_entry_collateral_buffer_terminal_reduce_only_submission_rejected',
            real_exchange_liquidation=False))
    output.mkdir(parents=True, exist_ok=False)
    pd.DataFrame(records).to_csv(output/'original-bh-failure-causes.csv', index=False)
    (output/'original-bh-diagnostics.json').write_text(json.dumps(dict(
        attempted_cells=30, successful_cells=30-len(records), reproduced_failures=len(records),
        failures=records, interpretation='PaperBroker reserves entry notional from cash; unrealized gains do not replenish available collateral. Funding debit exhausts the opening buffer before terminal order admission. This is not exchange maintenance margin or certified liquidation.'), indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    summarize(args.source, args.output)
