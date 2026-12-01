"""Recover original rejection causes from a completed continuous account ledger."""
import argparse
from decimal import Decimal
import json
from pathlib import Path

from factorlab.research.execution_rejections import recover_rejections, summarize_rejections


def recover(database, receipts_path, account):
    evidence = recover_rejections(database, account)
    with Path(receipts_path).open(encoding='utf-8') as stream:
        receipts = {row['date']: row['receipt'] for row in map(json.loads, stream)}
    prices = {}
    for row in evidence:
        receipt = receipts[row['event_time'].date().isoformat()]
        symbol = row['symbol']
        quantity = abs(Decimal(str(receipt['symbols'][symbol]['original_quantity'])))
        notional = abs(Decimal(str(receipt['trade_target_notional'][symbol])))
        prices[row['child_id']] = notional / quantity
    return dict(events=evidence, causes=summarize_rejections(evidence, prices))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True, type=Path)
    parser.add_argument('--receipts', required=True, type=Path)
    parser.add_argument('--account', required=True)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    result = recover(args.database, args.receipts, args.account)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, indent=2, default=str)
    print(json.dumps(result['causes'], default=str))


if __name__ == '__main__':
    main()
