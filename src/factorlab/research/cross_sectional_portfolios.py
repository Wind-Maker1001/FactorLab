"""Compatibility import for canonical portfolio construction."""
from factorlab.portfolio.construction import construct_targets
from factorlab.research.cross_sectional_portfolios_frozen import METHODS, candidate_registry

__all__ = ['METHODS', 'candidate_registry', 'construct_targets']
