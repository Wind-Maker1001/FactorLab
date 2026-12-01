"""Historical strategy account inputs from durable financing observations."""
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
import json

from factorlab.strategies.events import StrategyInputUnavailable
from factorlab.trading.contracts import utc
from factorlab.trading.equity_financing import EconomicCharges
from factorlab.trading.storage import decode

from .financing import FinancingLifecycle


def signal_allocation(store, account_id, owner, cutoff):
    """Reconstruct economics at cutoff and use the last observed official risk.

    Risk is an as-of broker observation, not a synthetic cutoff valuation. A
    later durable observation must close and validate any economic replay gap.
    """
    utc(cutoff)
    prefix = 'financing-basis:' + sha256(account_id.encode()).hexdigest() + ':'
    # Capture uses UTC isoformat: '+' sorts before '.', so the six-digit
    # cutoff includes both spellings of an exact second and permits an index seek.
    boundary_id = prefix + cutoff.isoformat(timespec='microseconds')

    def boundary(operator, order):
        row = store.db.execute(
            f'SELECT payload FROM events WHERE id GLOB ? AND id {operator} ? '
            f'ORDER BY id {order} LIMIT 1',
            (prefix + '*', boundary_id)).fetchone()
        return None if row is None else decode(json.loads(row[0]))

    observation = boundary('<=', 'DESC')
    if observation is None:
        raise StrategyInputUnavailable('historical account observation required')
    if (observation.get('official_equity') is None
            or observation.get('maintenance_margin') is None):
        raise StrategyInputUnavailable('historical official risk observation required')
    state = observation
    if observation['at'] < cutoff:
        following = boundary('>', 'ASC')
        if following is None:
            raise StrategyInputUnavailable('closed historical account replay interval required')
        lifecycle = FinancingLifecycle.__new__(FinancingLifecycle)
        lifecycle.store, lifecycle.account_id = store, account_id
        try:
            segments = lifecycle._intervals(observation, following)
        except ValueError as error:
            raise StrategyInputUnavailable('historical account replay unavailable: ' + str(error)) from error
        if (segments == [(observation, following)]
                and (observation['economic_fingerprint'] != following['economic_fingerprint']
                     or observation['confirmation_cut'] != following['confirmation_cut']
                     or observation.get('capital_cut') != following.get('capital_cut')
                     or observation.get('corporate_ids') != following.get('corporate_ids'))):
            raise StrategyInputUnavailable('historical account mutations cannot be proven')
        state = next((first for first, last in reversed(segments)
                      if first['at'] <= cutoff <= last['at']), None)
        if state is None:
            raise StrategyInputUnavailable('historical account replay does not cover cutoff')
    if owner not in state['sleeves']:
        raise StrategyInputUnavailable('historical strategy sleeve required')
    funding = store.allocation_basis(account_id, owner)
    if funding is None:
        raise StrategyInputUnavailable('strategy allocation required')
    sleeve = state['sleeves'][owner]
    try:
        adjustments = EconomicCharges(store).adjustments(
            account_id, owner, currency='USD', through=cutoff, cash_as_of=cutoff)
    except ValueError as error:
        raise StrategyInputUnavailable(str(error)) from error
    adjustment = sum((charge.amount for charge in adjustments), Decimal(0))
    return dict(allocation_id=funding['allocation_id'], currency='USD',
                capital=funding['capital'] + sleeve['capital'][0], cash=sleeve['cash'],
                positions=deepcopy(sleeve['holdings']),
                nav_adjustment=adjustment,
                margin_call=observation['official_equity'] < observation['maintenance_margin'])
