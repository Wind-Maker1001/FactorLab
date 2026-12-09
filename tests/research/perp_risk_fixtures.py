"""Synthetic perpetual-risk arithmetic fixtures."""
from datetime import datetime, timedelta, timezone

from factorlab.research.perp_risk import D, Frame, Rules, Tier

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def synthetic_rule(initial='.1'):
    return Rules('mc-perp-risk/v1', 'SYNTHUSDT', D(1),
        (Tier(D(0), D(1000000), D(initial), D('.05'), D(0)),),
        START, START+timedelta(days=365), 'MC-04 synthetic arithmetic, not Binance rules',
        D('.0004'), D('.001'))


def price_frames(prices, *, rule, budget, contracts, start=START, step=timedelta(hours=8)):
    prices = tuple(D(str(p)) for p in prices)
    quantity = contracts * rule.contract_unit_base
    return tuple(Frame(start+i*step, (rule.position(contracts, prices[0], price),),
                       budget+quantity*(price-prices[0])) for i, price in enumerate(prices))


def monte_carlo_frames(result, *, path_id, asset_id, rule, budget, contracts, start, step):
    """Consume asset prices, never the Runner's fixed-weight NAV reference."""
    if result.asset_paths is None:
        raise ValueError('MonteCarloRunner save_full_paths=True required')
    return price_frames(result.asset_paths[path_id, :, asset_id], rule=rule, budget=budget,
                        contracts=contracts, start=start, step=step)
