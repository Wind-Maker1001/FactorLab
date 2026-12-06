"""Bounded arithmetic on saved P21-03 results; never invokes a replay."""
import argparse
from decimal import Decimal as D
import json
from pathlib import Path

parser = argparse.ArgumentParser(__doc__)
parser.add_argument('--root', required=True, type=Path)
parser.add_argument('--output', required=True, type=Path)
args = parser.parse_args()
source = args.root / 'docs/validation/p21-03/capacity/capacity.jsonl'
rows = [json.loads(line) for line in source.read_text(encoding='utf-8').splitlines()]
results = []
for row in rows:
    capital = D(row['capital'])
    notional = D(row['baseline_filled_notional'])
    fees = D(row['baseline_fees'])
    slip = D(row['baseline_embedded_slippage'])
    nav = D(row['baseline_terminal_nav'])
    funding = D(str(row['baseline_funding']))
    result = dict(capital=str(capital), coefficient=row['coefficient'],
                  evidence_class='SAVED_REPLAY_DERIVATION_WITH_SCENARIO_OVERLAY',
                  net_return=row['fixed_fill_scenario_net_return'],
                  impact_bps_initial_capital=str(D(row['incremental_impact_cash_cost']) / capital * 10000))
    if D(row['coefficient']) == 0:
        result.update(turnover=str(notional / capital), effective_fee_bps=str(fees / notional * 10000),
                      embedded_slippage_bps=str(slip / notional * 10000),
                      fees_bps_initial_capital=str(fees / capital * 10000),
                      slippage_bps_initial_capital=str(slip / capital * 10000),
                      funding_bps_initial_capital=str(funding / capital * 10000),
                      funding_to_execution_cost=str(funding / (fees + slip)),
                      residual_before_funding_and_costs=str(nav - capital - funding + fees + slip),
                      residual_return=str((nav - capital - funding + fees + slip) / capital),
                      no_fee_no_slippage_fixed_fill_return=str((nav + fees + slip) / capital - 1),
                      return_change_per_extra_fee_bp=str(-notional / capital / 10000),
                      accepted_attempt_rate=row['replay_fill_rate'], trades=row['replay_trades'],
                      rejected_attempts=row['replay_rejected_attempts'],
                      maximum_lagged_proxy_participation=row['maximum_fill_participation'],
                      fee_counterfactuals=[dict(multiplier=str(m), evidence_class='FIXED_FILL_COUNTERFACTUAL',
                          net_return=str((nav + (1-m)*fees) / capital - 1))
                          for m in map(D, ['0', '0.5', '1', '2'])])
    results.append(result)
args.output.write_text(json.dumps(dict(study='R01-C', source=str(source),
    capacity_usdt=None, minimum_order_elasticity=None, participation_elasticity=None,
    results=results), indent=2) + '\n', encoding='utf-8')
for r in results:
    if D(r['coefficient']) == 0:
        print(json.dumps(r))
