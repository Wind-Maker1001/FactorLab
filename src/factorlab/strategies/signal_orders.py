"""Convert signed research targets using the frozen sector order policy."""


def target_weights_to_orders(*, target_weights, symbols, close, volume, quantities,
                             nav, factory_version=208, rebalance_band=.005,
                             positive_band=.018, volume_fraction=.001,
                             minimum_quantity=1e-8):
    """Return ordered adjusted-share instructions; None denotes no decision.

    Zero targets bypass the rebalance band, not the participation limit.
    ``factory_version`` identifies the parent order policy, not the sleeve label.
    """
    if target_weights is None:
        return []
    orders = []
    for symbol in symbols:
        price, prior_volume = close[symbol], volume[symbol]
        held, weight = quantities[symbol], target_weights[symbol]
        if not (price > 0 and prior_volume > 0):
            if held != 0:
                raise ValueError(('invalid quote', symbol))
            continue
        change = weight - held * price / nav
        band = positive_band if factory_version >= 212 and weight > 0 and held > 0 else rebalance_band
        if weight != 0 and abs(change) < band:
            continue
        delta = -held if weight == 0 else change * nav / price
        size = min(abs(delta), prior_volume * volume_fraction)
        if size > minimum_quantity:
            orders.append(dict(ticker=symbol, direction='BUY' if delta > 0 else 'SELL', amount=float(size)))
    return orders
