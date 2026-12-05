"""Bounded retrospective qualification of a retained Alpaca action response."""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from factorlab.integrations.alpaca.corporate_actions import execution_quantity_ratios


class RetainedAnnouncements:
    def __init__(self, rows):
        self.rows = rows

    def request(self, method, path, *, params):
        return self.rows


def audit(pages):
    dividends, splits, mergers = [], [], []
    for page in pages:
        actions = page['data']['corporate_actions']
        dividends.extend(dict(row, received_at=page['received_at'])
                         for row in actions.get('cash_dividends', []))
        splits.extend(dict(row, received_at=page['received_at'])
                      for row in actions.get('forward_splits', []))
        mergers.extend(actions.get('stock_mergers', []))
    conversions = []
    for row in splits:
        execution = datetime.fromisoformat(row['ex_date']).replace(hour=15, tzinfo=timezone.utc)
        terms = dict(id=row['id'], ca_type='split', initiating_symbol=row['symbol'],
                     ex_date=row['ex_date'], old_rate=str(row['old_rate']),
                     new_rate=str(row['new_rate']))
        ratios = execution_quantity_ratios(RetainedAnnouncements([terms, terms]),
            SimpleNamespace(timezone='America/New_York'), [row['symbol']],
            signal_cutoff=execution - timedelta(days=1), execution_at=execution)
        expected = Decimal(str(row['new_rate'])) / Decimal(str(row['old_rate']))
        if ratios != {row['symbol']: expected}:
            raise AssertionError(('split conversion mismatch', row['id'], ratios))
        conversions.append(dict(source=row, ratio=str(expected), controlled_pre_shares='100',
                                execution_basis_shares=str(100 * expected),
                                duplicate_official_identity_applied_once=True,
                                historical_pit_qualified=False))
    return dict(full_b_status='DATA_LIMITED', scope='RETAINED_SOURCE_AND_RETROSPECTIVE_SPLIT_UNITS',
                dividend_count=len(dividends), dividend_symbols=dict(Counter(r['symbol'] for r in dividends)),
                dividends=dividends, split_checks=conversions, stock_mergers=mergers,
                complete_range_proved=False, historical_availability_proved=False,
                actual_account_payment_proved=False, dividend_lifecycle_admitted=False,
                reason='US record/ex-date semantics and historical availability are not qualified; '
                       'market action observations are not account payment receipts.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--actions', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = audit(json.loads(args.actions.read_text(encoding='utf-8')))
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write('\n')
    print(json.dumps({key: result[key] for key in ('full_b_status', 'scope', 'dividend_count')}))


if __name__ == '__main__':
    main()
