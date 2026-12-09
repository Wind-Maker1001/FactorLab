"""Bounded, close-known factor expression contracts."""

from dataclasses import dataclass, field
from enum import Enum
import math
from typing import Any, Dict, Optional, Tuple

import pandas as pd

FIELDS = (
    "adj_open", "adj_high", "adj_low", "adj_close",
    "raw_open", "raw_high", "raw_low", "raw_close",
    "volume", "amount", "turnover", "RET1",
)
OPERATORS = (
    "Field", "Const", "Lag", "Delta", "RollingMean", "RollingStd",
    "Add", "Sub", "Mul", "SafeDiv",
)


class ErrorCode(str, Enum):
    INVALID_AST = "INVALID_AST"
    UNAUTHORIZED_NODE = "UNAUTHORIZED_NODE"
    UNAUTHORIZED_FIELD = "UNAUTHORIZED_FIELD"
    INVALID_PARAMETER = "INVALID_PARAMETER"
    TYPE_MISMATCH = "TYPE_MISMATCH"
    PRICE_BASIS_MISMATCH = "PRICE_BASIS_MISMATCH"
    NON_DIMENSIONLESS = "NON_DIMENSIONLESS"
    COMPLEXITY_LIMIT = "COMPLEXITY_LIMIT"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    INVALID_INPUT = "INVALID_INPUT"


class DiscoveryError(ValueError):
    def __init__(self, code, message):
        self.code = ErrorCode(code)
        super().__init__("%s: %s" % (self.code.value, message))


@dataclass(frozen=True)
class Node:
    op: str
    args: Tuple["Node", ...] = ()
    value: Any = None
    param: Optional[int] = None


class ExpressionLimits:
    def __post_init__(self):
        for name, ceiling in (
            ("max_depth", 5), ("max_nodes", 15),
            ("max_rolling_operators", 2), ("max_lookback", 130),
            ("max_panel_rows", 250000), ("max_cell_operations", 50000000),
            ("max_cached_subexpressions", 2000), ("max_cache_bytes", 134217728),
        ):
            value = getattr(self, name)
            if type(value) is not int or not 1 <= value <= ceiling:
                raise DiscoveryError(ErrorCode.INVALID_PARAMETER, "invalid bounded " + name)
        for name, allowed in (
            ("operators", OPERATORS), ("fields", FIELDS),
            ("windows", (5, 10, 20, 60)), ("lags", (1, 5, 10, 20, 60)),
        ):
            values = getattr(self, name)
            if (type(values) is not tuple or not values
                    or len(set(values)) != len(values)
                    or any(value not in allowed for value in values)
                    or (name in ("windows", "lags")
                        and any(type(value) is not int for value in values))):
                raise DiscoveryError(ErrorCode.INVALID_PARAMETER, "invalid whitelist " + name)
        for name in ("max_expression_seconds", "max_total_seconds"):
            value = getattr(self, name)
            if (isinstance(value, bool) or not isinstance(value, (float, int))
                    or not math.isfinite(value) or value <= 0):
                raise DiscoveryError(ErrorCode.INVALID_PARAMETER, name)


@dataclass(frozen=True)
class ExpressionConfig(ExpressionLimits):
    operators: Tuple[str, ...] = OPERATORS
    fields: Tuple[str, ...] = FIELDS
    windows: Tuple[int, ...] = (5, 10, 20, 60)
    lags: Tuple[int, ...] = (1, 5, 10, 20, 60)
    max_depth: int = 5
    max_nodes: int = 15
    max_rolling_operators: int = 2
    max_lookback: int = 130
    max_panel_rows: int = 250000
    max_cell_operations: int = 50000000
    max_cached_subexpressions: int = 2000
    max_cache_bytes: int = 134217728
    max_expression_seconds: float = 10.0
    max_total_seconds: float = 120.0

@dataclass(frozen=True)
class CompiledExpression:
    node: Node
    canonical_ast: Dict[str, Any]
    canonical_json: str
    expression: str
    expression_sha256: str
    dimension: Any
    complexity: Dict[str, int]
    lookback: int


@dataclass
class ExecutionResult:
    values: pd.Series
    status: str
    reason_counts: Dict[str, int] = field(default_factory=dict)
    elapsed_seconds: float = 0.0
    estimated_cell_operations: int = 0
    valid_count: int = 0
    cache_hits: int = 0
    peak_cache_bytes: int = 0
