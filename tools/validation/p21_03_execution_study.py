"""Analyze saved official Demo and Funding Carry captures without trading."""
import argparse
from decimal import Decimal as D
import json
from pathlib import Path
import time

from factorlab.research.execution_tca import Context, analyze_store, write_report
from factorlab.research.execution_tca.demo import analyze_demo
from factorlab.research.execution_tca.funding import analyze_funding_capture
from factorlab.research.execution_tca.report import dumps
from factorlab.research.execution_tca.store import readonly
from factorlab.trading.storage import decode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--controller', type=Path, required=True)
    parser.add_argument('--portfolio', type=Path, required=True)
    parser.add_argument('--funding-capture', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    started = time.perf_counter()
    totals = dict(fees=D(0), price_cost=D(0), decision_known=0, orders=0)
    portfolio_orders = {}
    context = Context('acquisition-account', 'journal-strategy', None, 'USDT', 'OFFICIAL_PAPER', 'existing-binance-demo-backup')

    def official_rows():
        for row in analyze_demo(args.controller, args.portfolio, context):
            # Public reports retain order linkage but not the private account ID.
            row['account'] = 'binance-demo-account-1'
            totals['orders'] += 1
            if totals['orders'] > 10000:
                raise ValueError('empirical cross-layer study exceeds 10000-order budget')
            portfolio_orders[row['client_order_id']] = (row['filled_quantity'], row['fee'])
            if row['fee'] is not None:
                totals['fees'] += row['fee']
            if row['price_cost'] is not None:
                totals['decision_known'] += 1
                totals['price_cost'] += row['price_cost']
            yield row
    write_report(official_rows(), args.output / 'binance-demo')
    cross_layer = dict(controller_orders=0, matched_quantities_and_fees=0, unmatched_controller_orders=0)
    for row in analyze_store(args.controller, context):
        cross_layer['controller_orders'] += 1
        counterpart = portfolio_orders.get(row['client_order_id'])
        if counterpart is None:
            cross_layer['unmatched_controller_orders'] += 1
        elif counterpart != (row['filled_quantity'], row['fee']):
            raise ValueError('controller and portfolio cumulative execution economics differ')
        else:
            cross_layer['matched_quantities_and_fees'] += 1
    funding_totals = dict(fees=D(0), execution_price_cost=D(0), fills=0)

    def funding_rows():
        for row in analyze_funding_capture(args.funding_capture):
            funding_totals['fills'] += 1
            funding_totals['fees'] += row['fee']
            funding_totals['execution_price_cost'] += row['execution_price_cost']
            yield row
    write_report(funding_rows(), args.output / 'funding-carry')
    audit = json.loads((args.funding_capture / 'independent-audit.json').read_text(encoding='utf-8'))
    summary = json.loads((args.funding_capture / 'research-summary.json').read_text(encoding='utf-8'))
    funding_totals.update(existing_independent_audit=audit,
                          baseline_funding=D(str(summary['funding'])), baseline_nav=D(str(summary['final_nav'])),
                          fee_error=funding_totals['fees'] - D(str(summary['fees'])),
                          execution_cost_error=funding_totals['execution_price_cost'] - D(str(summary['slippage'])),
                          rejected_unsubmitted_attempts=summary['rejected_orders'],
                          nav_recomputed_by_tca=False)
    if abs(funding_totals['fee_error']) > D('.000001') or abs(funding_totals['execution_cost_error']) > D('.000001'):
        raise ValueError('funding capture attribution does not reconcile')
    # Funding receipts are account cash flows, never execution charges.
    with readonly(args.controller) as db:
        funding_count = 0
        funding_amount = D(0)
        for payload, in db.execute("SELECT payload FROM events WHERE json_extract(payload,'$.type')='FundingEvent'"):
            event = decode(json.loads(payload))
            funding_count += 1
            funding_amount += event.amount
    observation_source = Path(__file__).resolve().parents[2] / 'docs/validation/p17-05/evidence.json'
    observation = json.loads(observation_source.read_text(encoding='utf-8'))['continuation']['official_paper_observation']
    alpaca = dict(evidence_class='OFFICIAL_PAPER', source='docs/validation/p17-05/evidence.json',
                  account_observations=1, observation=observation, loaded_order_evidence_rows=0,
                  actual_order_count=None, fill_rate=None, partial_order_rate=None, rejection_rate=None,
                  cancellation_rate=None, vwap=None, price_cost=None, execution_latencies=None,
                  reason='Saved official observation has no order-level confirmations or historical benchmarks',
                  historical_unallocated_regulatory_charges=[dict(date='2026-11-30', activity_type=kind, amount_usd='-0.01', order_id=None)
                                                            for kind in ('REG', 'CAT')],
                  regulatory_source='docs/validation/p16-01/REPORT.md',
                  charges_allocated_to_strategy=False, new_trading_activity=False)
    (args.output / 'alpaca-paper.json').write_text(dumps(alpaca) + '\n', encoding='utf-8')
    result = dict(binance=totals, binance_controller_portfolio_reconciliation=cross_layer,
                  binance_account_funding_receipts=funding_count,
                  binance_account_funding_amount=funding_amount, funding_attributed_to_orders=False,
                  funding_replay=funding_totals, elapsed_seconds=time.perf_counter() - started)
    (args.output / 'reconciliation.json').write_text(dumps(result) + '\n', encoding='utf-8')
    print(dumps(result))


if __name__ == '__main__':
    main()
