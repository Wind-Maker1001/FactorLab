"""Economic evaluation of PM-02 complete feasible-state payout matrices."""
from dataclasses import dataclass
from decimal import Decimal

from factorlab.trading.contracts import decimal_value

D = Decimal


@dataclass(frozen=True)
class Guarantee:
    minimum_payout: Decimal | None
    total_cost: Decimal
    net_edge: Decimal | None
    state_payouts: tuple[Decimal | None, ...]
    evidence_level: str
    reason: str | None


def evaluate(matrix, quantities, entry_prices, fees, *, evidence_level, relation,
             cost_fx=None, payout_fx=None):
    """All legs are fully collateralized long claims; no naked synthetic shorts.

    Refund fractions multiply entry price, excluding nonrefundable fees.
    Single-platform output defaults to its native payout currency. Cross-platform
    costs and final payouts require explicit FX valuations; any stated minimum is
    conditional on these FX assumptions, not a guarantee against FX movements.
    An incomplete state space or unverified relation has no guaranteed minimum.
    """
    if matrix['schema_version'] != 1 or evidence_level not in {'A', 'B', 'C'}:
        raise ValueError('unsupported schema or evidence level')
    legs, states = matrix['legs'], matrix['states']
    ids = [leg['leg_id'] for leg in legs]
    if not ids or len(set(ids)) != len(ids) or not states:
        raise ValueError('unique legs and nonempty states required')
    if any(set(values) != set(ids) for values in (quantities, entry_prices, fees)):
        raise ValueError('economic inputs must cover exactly the matrix legs')
    for leg in ids:
        decimal_value(quantities[leg], 'quantity')
        decimal_value(entry_prices[leg], 'entry price')
        decimal_value(fees[leg], 'fees')
        if entry_prices[leg] > 1:
            raise ValueError('entry price is not a payout fraction')
    if len({leg.get('platform') for leg in legs}) > 1 and (cost_fx is None or payout_fx is None):
        raise ValueError('cross-platform economics requires explicit entry and payout currency valuations')
    cost_fx = {key: D(1) for key in ids} if cost_fx is None else cost_fx
    payout_fx = {key: D(1) for key in ids} if payout_fx is None else payout_fx
    for rates in (cost_fx, payout_fx):
        if set(rates) != set(ids):
            raise ValueError('FX must cover exactly the matrix legs')
        for rate in rates.values():
            decimal_value(rate, 'FX value', positive=True)
    cost = sum(((quantities[k] * entry_prices[k] + fees[k]) * cost_fx[k] for k in ids), D(0))
    payout = matrix['payoffs']
    refunds = matrix.get('refund_cost_fraction', [['0'] * len(ids) for _ in states])
    if len(payout) != len(states) or len(refunds) != len(states):
        raise ValueError('state/matrix dimensions disagree')
    values = []
    for row, refund in zip(payout, refunds):
        if len(row) != len(ids) or len(refund) != len(ids):
            raise ValueError('leg/matrix dimensions disagree')
        if any(value is None for value in [*row, *refund]):
            if matrix['complete']:
                raise ValueError('complete matrix contains unspecified payouts')
            values.append(None)
            continue
        amounts = []
        for i, key in enumerate(ids):
            fixed, fraction = D(row[i]), D(refund[i])
            decimal_value(fixed, 'state payoff')
            decimal_value(fraction, 'refund fraction')
            if fraction > 1:
                raise ValueError('refund fraction exceeds cost')
            amounts.append(quantities[key] * (fixed + fraction * entry_prices[key]) * payout_fx[key])
        values.append(sum(amounts, D(0)))
    verified = (relation['status'] == 'PROVED'
                and relation['semantic_status'] == 'VERIFIED'
                and relation['history_status'] == 'VERIFIED')
    reason = None if matrix['complete'] and verified else 'incomplete states or unverified logical/semantic/history evidence'
    minimum = min(values) if reason is None else None
    return Guarantee(minimum, cost, None if minimum is None else minimum - cost,
                     tuple(values), evidence_level, reason)


def outcome_matches(outcome, token_id, native_outcome, native_token_id):
    """PM-01 preserves native labels; token identity dominates binary spelling."""
    if token_id is not None:
        return token_id == native_token_id
    if native_token_id is not None:
        return False
    if outcome in {'YES', 'NO'} and native_outcome is not None:
        return native_outcome.upper() == outcome
    return outcome == native_outcome


def executable_value(guarantee):
    return (guarantee.evidence_level in {'B', 'C'} and guarantee.net_edge is not None
            and guarantee.net_edge > 0)
