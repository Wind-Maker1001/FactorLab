"""Explicit settlement scenarios and the PM-02/PM-03 decimal matrix boundary."""
from decimal import Decimal
from itertools import product


def decimal(value):
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError('finite decimal required')
    return result


def build_matrix(context, legs, settlement_scenarios, *, rule_refs=(), max_states=4096):
    """Legs map expression_index and outcome; scenario completeness is caller evidence.

    Each scenario contains one state per leg, with status, fixed_payout and
    refund_cost_fraction for abnormal outcomes. Normal outcomes use Boolean truth.
    The scenarios must describe all allowed joint exceptions, not independent guesses.
    """
    ids = [leg['leg_id'] for leg in legs]
    if not legs or len(ids) != len(set(ids)):
        raise ValueError('nonempty unique legs required')
    for leg in legs:
        if leg['outcome'] not in ('YES', 'NO'):
            raise ValueError('map categorical outcomes to explicit predicates before matrix construction')
        if not 0 <= leg['expression_index'] < len(context.expressions):
            raise ValueError('invalid expression index')
    projection = context.feasible_truth_states(max_states=max_states)
    states, payouts, refunds = [], [], []
    complete = projection['complete'] and settlement_scenarios['complete']
    reasons = [projection['reason']] if projection['reason'] else []
    if not settlement_scenarios['scenarios']:
        raise ValueError('explicit settlement scenarios required')
    for truth_state, scenario in product(projection['states'], settlement_scenarios['scenarios']):
        row, fraction = [], []
        for leg in legs:
            settlement = scenario['settlements'][leg['leg_id']]
            status = settlement['status']
            if status == 'normal':
                truth = truth_state['truth'][leg['expression_index']]
                row.append(str(int(truth if leg['outcome'] == 'YES' else not truth)))
                fraction.append('0')
            elif status in ('cancelled', 'invalid', 'refund', 'postponed'):
                if settlement.get('fixed_payout') is None or settlement.get('refund_cost_fraction') is None:
                    complete = False
                    reasons.append('UNSPECIFIED_EXCEPTION_PAYOUT:' + leg['leg_id'])
                    row.append(None)
                    fraction.append(None)
                else:
                    fixed = decimal(settlement['fixed_payout'])
                    refund = decimal(settlement['refund_cost_fraction'])
                    if fixed < 0 or not 0 <= refund <= 1:
                        raise ValueError('invalid settlement payout')
                    row.append(str(fixed))
                    fraction.append(str(refund))
            else:
                raise ValueError('unknown settlement status')
        states.append(dict(state_id=str(len(states)), scenario_id=scenario['scenario_id'],
                           settlements=scenario['settlements'], truth=truth_state['truth'],
                           witness=truth_state['witness']))
        payouts.append(row)
        refunds.append(fraction)
    return dict(schema_version=1, legs=[{k: v for k, v in leg.items() if k != 'expression_index'} for leg in legs],
                states=states, payoffs=payouts, refund_cost_fraction=refunds,
                complete=complete, reasons=sorted(set(reasons)), rule_refs=list(rule_refs),
                assumptions=list(context.assumptions) + list(settlement_scenarios['assumptions']))


def resolved_payoffs(matrix, entry_costs):
    if not matrix['complete']:
        raise ValueError('incomplete state/settlement coverage cannot establish a guarantee')
    n = len(matrix['legs'])
    if len(entry_costs) != n or not matrix['states']:
        raise ValueError('entry costs and nonempty matrix required')
    costs = tuple(decimal(x) for x in entry_costs)
    if any(x < 0 for x in costs):
        raise ValueError('entry costs must be nonnegative')
    if len(matrix['payoffs']) != len(matrix['states']) or len(matrix['refund_cost_fraction']) != len(matrix['states']):
        raise ValueError('matrix row mismatch')
    rows = []
    for fixed, refunds in zip(matrix['payoffs'], matrix['refund_cost_fraction']):
        if len(fixed) != n or len(refunds) != n:
            raise ValueError('matrix column mismatch')
        amounts = []
        for value, fraction, cost in zip(fixed, refunds, costs):
            value, fraction = decimal(value), decimal(fraction)
            if value < 0 or not 0 <= fraction <= 1:
                raise ValueError('invalid payout values')
            amounts.append(value + fraction * cost)
        rows.append(tuple(amounts))
    return costs, tuple(rows)


def evaluate_portfolio(matrix, entry_costs, quantities):
    costs, rows = resolved_payoffs(matrix, entry_costs)
    quantities = tuple(decimal(q) for q in quantities)
    if len(quantities) != len(costs) or any(q < 0 for q in quantities):
        raise ValueError('one nonnegative quantity per leg required')
    cost = sum((c*q for c, q in zip(costs, quantities)), Decimal(0))
    payouts = [sum((p*q for p, q in zip(row, quantities)), Decimal(0)) for row in rows]
    return dict(cost=str(cost), payouts=[str(p) for p in payouts],
                minimum_payout=str(min(payouts)), minimum_profit=str(min(payouts)-cost))
