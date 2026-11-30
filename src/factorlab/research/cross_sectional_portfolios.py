"""Compatibility entry points for cross-sectional portfolio construction."""
from factorlab.portfolio.construction import (
    _allocate, _joint_control, _neutralize, construct_targets,
)
from .cross_sectional_portfolios_frozen import METHODS, candidate_registry
