"""Replay frozen normalized PM-01 books and ex-ante episode decisions offline."""
import argparse
from datetime import timedelta
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace

from .account import VirtualAccount
from .engine import Decision, LegOrder, Replay, SettlementEvent
from ..research.fees import FeeRule
from ..research.performance import aggregate_views
from ..research.study import instant

D = Decimal


def run(config, records):
    accounts = {platform: VirtualAccount(platform, value['currency'], D(value['initial_cash']))
                for platform, value in config['accounts'].items()}
    fees = [FeeRule(platform=row['platform'], effective_from=instant(row['effective_from']),
                    effective_to=instant(row['effective_to']), source=row['source'],
                    formula=row['formula'], rate=D(row['rate']), quantum=D(row['quantum']),
                    rounding=row.get('rounding', 'ceiling'), exponent=row.get('exponent', 1),
                    minimum=D(row.get('minimum', '0')), rounding_scope=row['rounding_scope'],
                    balance_quantum=D(row.get('balance_quantum', '.01'))) for row in config['fee_rules']]
    snapshots = []
    for record in records:
        if record['kind'] != 'OrderBookSnapshot':
            continue
        row = {k: v for k, v in record.items() if k != 'kind'}
        # Structural JSON adapter to PM-01's public record fields; direct
        # callers can pass its dataclasses without this deserialization step.
        row['source'] = SimpleNamespace(**row['source'])
        row['levels'] = tuple(SimpleNamespace(**{**v, 'price': D(v['price']), 'quantity': D(v['quantity'])})
                              for v in row['levels'])
        snapshots.append(SimpleNamespace(**row))
    decisions = [Decision(row['episode_id'], instant(row['observed_at']),
                          tuple(LegOrder(**{**leg, **{key: D(leg[key]) for key in
                              ('quantity', 'step', 'limit_price', 'price_tick')}}) for leg in row['legs']))
                 for row in config['decisions']]
    settlements = [SettlementEvent(row['platform'], row['leg_id'], instant(row['observed_at']),
                                   row['event_id'], row['kind'], D(row.get('payout', '0')),
                                   D(row.get('refund_fraction', '0')))
                   for row in config.get('settlements', [])]
    replay = Replay(accounts, fees, latency=timedelta(milliseconds=config['latency_ms']),
                    max_age=timedelta(milliseconds=config['max_age_ms']),
                    max_skew=timedelta(milliseconds=config['max_skew_ms']),
                    resolution=timedelta(milliseconds=config['resolution_ms']),
                    evidence_level=config['evidence_level'])
    results = replay.run(snapshots, decisions, settlements)
    at = instant(config['valuation']['at'])
    views = [account.view(at,
                          {key: D(value) for key, value in config['valuation']['marks'][platform].items()},
                          fx=D(config['valuation']['fx'][platform])) for platform, account in accounts.items()]
    return dict(schema_version=1, evidence_level=config['evidence_level'],
                episodes=results, platforms=views, portfolio=aggregate_views(views),
                journal={key: account.journal for key, account in accounts.items()},
                decisions=len(results), completed=sum(row['complete'] for row in results),
                completion_rate=sum(row['complete'] for row in results) / len(results) if results else None,
                assumptions=config['assumptions'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--observations', type=Path, required=True)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding='utf-8'))
    records = [json.loads(line) for line in args.observations.read_text(encoding='utf-8').splitlines() if line.strip()]
    result = run(config, records)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / 'replay.json').write_text(json.dumps(result, default=str, indent=2), encoding='utf-8')
    print(json.dumps(result['portfolio'], default=str))


if __name__ == '__main__':
    main()
