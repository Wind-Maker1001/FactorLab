"""Validated pre-declared inference options, independent of evaluation execution."""

from dataclasses import dataclass
import math

import numpy as np


class RobustnessError(ValueError):
    """Unsafe inputs or an invalid pre-declared inference protocol."""


@dataclass(frozen=True)
class RobustnessOptions:
    confidence_level: float = 0.95
    hac_lags: int = 20
    bootstrap_block_days: int = 20
    bootstrap_repetitions: int = 2000
    min_valid_days: int = 60
    min_coverage: float = 0.8
    holding_days: int = 5
    random_seed: int = 42

    def __post_init__(self) -> None:
        for name in (
            "hac_lags", "bootstrap_block_days", "bootstrap_repetitions",
            "min_valid_days", "holding_days", "random_seed",
        ):
            value = getattr(self, name)
            if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)):
                raise RobustnessError("%s must be an integer" % name)
            object.__setattr__(self, name, int(value))
        if self.holding_days < 1 or self.hac_lags < max(0, self.holding_days - 1):
            raise RobustnessError("hac_lags must cover holding_days - 1 overlapping lags")
        if self.bootstrap_block_days < self.holding_days:
            raise RobustnessError("bootstrap_block_days must be at least holding_days")
        if self.bootstrap_repetitions < 100:
            raise RobustnessError("bootstrap_repetitions must be at least 100")
        if self.min_valid_days < max(2, self.hac_lags + 1, 2 * self.bootstrap_block_days):
            raise RobustnessError("min_valid_days must exceed hac_lags and cover two blocks")
        if not 0 <= self.random_seed <= 2 ** 32 - 1:
            raise RobustnessError("random_seed must fit an unsigned 32-bit integer")
        for name in ("confidence_level", "min_coverage"):
            value = getattr(self, name)
            if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.number)):
                raise RobustnessError("%s must be a finite real number" % name)
            if np.iscomplexobj(value) or not math.isfinite(float(value)):
                raise RobustnessError("%s must be a finite real number" % name)
            object.__setattr__(self, name, float(value))
        if not 0 < self.confidence_level < 1 or not 0 < self.min_coverage <= 1:
            raise RobustnessError("confidence_level and min_coverage must be valid probabilities")


