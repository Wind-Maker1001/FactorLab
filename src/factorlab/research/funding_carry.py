"""Independent fill-price and reference-price attribution for funding carry."""
from decimal import Decimal

import pandas as pd


def append_observations(previous, current, cutoff):
    """Extend an observed panel without accepting revisions to its known prefix.

    Bars at cutoff are new opens; funding at cutoff was already settled by the
    previous observation. Universe identities and execution metadata stay frozen.
    """
    from factorlab.research.cross_sectional_data import ResearchPanel
    cutoff = pd.Timestamp(cutoff)
    bars, funding = {}, {}
    for symbol, prior in previous.bars.items():
        new = current.bars.get(symbol, prior.iloc[:0])
        bars[symbol] = pd.concat([prior.loc[prior.index < cutoff], new.loc[new.index >= cutoff]])
        old_events = previous.funding[symbol]
        new_events = current.funding.get(symbol, old_events.iloc[:0])
        funding[symbol] = pd.concat([old_events.loc[old_events.timestamp <= cutoff],
            new_events.loc[new_events.timestamp > cutoff]], ignore_index=True)
    return ResearchPanel(bars, funding, previous.metadata, previous.qualification,
                         current.data_version, current.source_identity)


def price_attribution(fills):
    """Attribute a fully liquidated signed fill ledger to its economic sides.

    Reference prices value the same executed quantities, not counterfactual orders.
    Fees and execution shortfall on a reversal are split at the closing quantity.
    """
    zero = Decimal(0)
    inventory = {}
    sides = {side: dict(actual_price_pnl=zero, reference_price_pnl=zero,
                       fees=zero, slippage=zero) for side in ('long', 'short')}
    for row in fills.to_dict('records'):
        quantity = Decimal(str(row['quantity']))
        change = quantity if row['side'] == 'BUY' else -quantity
        price = Decimal(str(row['price']))
        reference = Decimal(str(row['reference_price']))
        fee = Decimal(str(row['fee']))
        held, actual_entry, reference_entry = inventory.get(row['symbol'], (zero, zero, zero))
        closing = min(abs(held), quantity) if held * change < 0 else zero
        opening = quantity - closing
        if closing:
            side = sides['long' if held > 0 else 'short']
            sign = 1 if held > 0 else -1
            side['actual_price_pnl'] += closing * (price - actual_entry) * sign
            side['reference_price_pnl'] += closing * (reference - reference_entry) * sign
        for amount, direction in ((closing, held), (opening, change)):
            if amount:
                side = sides['long' if direction > 0 else 'short']
                side['fees'] += fee * amount / quantity
                side['slippage'] += (price - reference) * (1 if change > 0 else -1) * amount
        remainder = held + change
        if held * change >= 0:
            actual_entry = (abs(held) * actual_entry + quantity * price) / abs(remainder)
            reference_entry = (abs(held) * reference_entry + quantity * reference) / abs(remainder)
        elif abs(change) > abs(held):
            actual_entry, reference_entry = price, reference
        inventory[row['symbol']] = remainder, actual_entry, reference_entry
    if any(position[0] for position in inventory.values()):
        raise ValueError('price attribution requires a fully liquidated capture')
    return pd.DataFrame({side: {key: float(value) for key, value in amounts.items()}
                         for side, amounts in sides.items()}).T.rename_axis('side')
