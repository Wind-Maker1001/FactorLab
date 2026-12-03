"""Construct pool/budget variants without sharing mutable strategy parameters."""
from copy import deepcopy


VARIANTS = ('expanded_equal', 'expanded_dynamic', 'native_pools_equal', 'native_pools_dynamic')


def portfolio_configurations(*, sleeves, symbols, account_policy=None, target_limits=None):
    """Return four independent configurations from named private sleeve declarations.

    Each sleeve supplies version, signal_parameters, and order_conversion in the
    common single-strategy contract. Portfolio allocation never changes its cash.
    """
    configurations = {}
    for variant in VARIANTS:
        pool_mode, method = variant.rsplit('_', 1)
        children = deepcopy(sleeves)
        for child in children.values():
            child['signal_parameters']['pool_mode'] = pool_mode
        configurations[variant] = dict(
            variant=variant, method=method, symbols=list(symbols), sleeves=children,
            account_policy=dict(account_policy or {}), target_limits=dict(target_limits or {}))
    return configurations
