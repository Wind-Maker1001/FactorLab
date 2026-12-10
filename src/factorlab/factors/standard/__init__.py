"""Versioned, trusted Alpha158 and Alpha360 formulas; no expression evaluation.

Inputs are ordinary OHLCV columns, including an explicitly supplied vwap.
Lookback counts preceding observations (not the current observation).
"""
# Formulas and operator semantics translated from Microsoft Qlib.
# Copyright (c) Microsoft Corporation. Licensed under the MIT License.
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
# The above copyright notice and this permission notice shall be included in
# all copies or substantial portions of the Software.
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
# THE SOFTWARE.
from dataclasses import dataclass
from functools import lru_cache
import operator
from typing import Sequence

import numpy as np
import pandas as pd

SEMANTICS_VERSION = "qlib-standard-v1"
WINDOWS = (5, 10, 20, 30, 60)


@dataclass(frozen=True)
class _Node:
    op: str
    args: tuple

    def _binary(self, other, op):
        return _Node(op, (self, other))

    def __add__(self, other): return self._binary(other, "+")
    def __sub__(self, other): return self._binary(other, "-")
    def __mul__(self, other): return self._binary(other, "*")
    def __truediv__(self, other): return self._binary(other, "/")
    def __rmul__(self, other): return _Node("*", (other, self))

    @property
    def expression(self):
        if self.op == "field": return "$" + self.args[0]
        args = [a.expression if isinstance(a, _Node) else str(a) for a in self.args]
        if self.op in _BINARY: return "(" + self.op.join(args) + ")"
        return self.op + "(" + ", ".join(args) + ")"

    @property
    def input_fields(self):
        if self.op == "field": return (self.args[0],)
        return tuple(sorted({f for a in self.args if isinstance(a, _Node) for f in a.input_fields}))

    @property
    def lookback(self):
        base = max((a.lookback for a in self.args if isinstance(a, _Node)), default=0)
        if self.op == "Ref": return base + self.args[1]
        if self.op in _ROLLING or self.op == "Corr": return base + self.args[-1] - 1
        if self.op == "Quantile": return base + self.args[1] - 1
        return base


_BINARY = {"+": operator.add, "-": operator.sub, "*": operator.mul,
           "/": operator.truediv, ">": operator.gt, "<": operator.lt}
_ROLLING = {"Mean": "mean", "Std": "std", "Sum": "sum", "Max": "max", "Min": "min",
            "Rank": "rank", "IdxMax": "idxmax", "IdxMin": "idxmin",
            "Slope": "slope", "Rsquare": "rsquare", "Resi": "resi"}


def _call(op, *args): return _Node(op, args)


@dataclass(frozen=True)
class FeatureDefinition:
    name: str
    node: _Node
    semantics_version: str = SEMANTICS_VERSION

    @property
    def expression(self): return self.node.expression
    @property
    def input_fields(self): return self.node.input_fields
    @property
    def lookback(self): return self.node.lookback


@lru_cache(maxsize=2)
def catalog(preset: str = "Alpha158") -> tuple[FeatureDefinition, ...]:
    """Return immutable definitions in the published preset's canonical order."""
    o, h, l, c, v, w = [_call("field", x) for x in ("open", "high", "low", "close", "volume", "vwap")]
    entries = []
    def add(name, node): entries.append(FeatureDefinition(name, node))
    if preset.lower() == "alpha360":
        for name, field in (("CLOSE", c), ("OPEN", o), ("HIGH", h), ("LOW", l), ("VWAP", w), ("VOLUME", v)):
            for lag in range(59, -1, -1):
                add(name + str(lag), (_call("Ref", field, lag) if lag else field) / (v + 1e-12 if name == "VOLUME" else c))
        return tuple(entries)
    if preset.lower() != "alpha158": raise ValueError(f"Unknown standard preset: {preset}")
    spread = h-l
    upper = h-_call("Greater", o, c)
    lower = _call("Less", o, c)-l
    shift = 2*c-h-l
    for name, node in zip(("KMID", "KLEN", "KMID2", "KUP", "KUP2", "KLOW", "KLOW2", "KSFT", "KSFT2"),
                          ((c-o)/o, spread/o, (c-o)/(spread+1e-12), upper/o, upper/(spread+1e-12), lower/o, lower/(spread+1e-12), shift/o, shift/(spread+1e-12))): add(name, node)
    for name, field in (("OPEN", o), ("HIGH", h), ("LOW", l), ("VWAP", w)): add(name+"0", field/c)
    delta = c-_call("Ref", c, 1)
    vd = v-_call("Ref", v, 1)
    ret = c/_call("Ref", c, 1)
    vr = _call("Log", v/_call("Ref", v, 1)+1)
    weighted = _call("Abs", ret-1)*v
    families = ("ROC", "MA", "STD", "BETA", "RSQR", "RESI", "MAX", "MIN", "QTLU", "QTLD", "RANK", "RSV", "IMAX", "IMIN", "IMXD", "CORR", "CORD", "CNTP", "CNTN", "CNTD", "SUMP", "SUMN", "SUMD", "VMA", "VSTD", "WVMA", "VSUMP", "VSUMN", "VSUMD")
    for family in families:
        for n in WINDOWS:
            def roll(op, x): return _call(op, x, n)
            up = roll("Mean", _call(">", c, _call("Ref", c, 1)))
            down = roll("Mean", _call("<", c, _call("Ref", c, 1)))
            def sums(d):
                p = roll("Sum", _call("Greater", d, 0))
                m = roll("Sum", _call("Greater", -1*d, 0))
                den = roll("Sum", _call("Abs", d))+1e-12
                return p/den, m/den, (p-m)/den
            sp, sn, sd = sums(delta)
            vp, vn, vs = sums(vd)
            nodes = {"ROC": _call("Ref", c, n)/c, "MA": roll("Mean", c)/c,
                     "STD": roll("Std", c)/c, "BETA": roll("Slope", c)/c,
                     "RSQR": roll("Rsquare", c), "RESI": roll("Resi", c)/c,
                     "MAX": roll("Max", h)/c, "MIN": roll("Min", l)/c,
                     "QTLU": _call("Quantile", c, n, .8)/c, "QTLD": _call("Quantile", c, n, .2)/c,
                     "RANK": roll("Rank", c), "RSV": (c-roll("Min", l))/(roll("Max", h)-roll("Min", l)+1e-12),
                     "IMAX": roll("IdxMax", h)/n, "IMIN": roll("IdxMin", l)/n,
                     "IMXD": (roll("IdxMax", h)-roll("IdxMin", l))/n,
                     "CORR": _call("Corr", c, _call("Log", v+1), n), "CORD": _call("Corr", ret, vr, n),
                     "CNTP": up, "CNTN": down, "CNTD": up-down,
                     "SUMP": sp, "SUMN": sn, "SUMD": sd, "VMA": roll("Mean", v)/(v+1e-12),
                     "VSTD": roll("Std", v)/(v+1e-12), "WVMA": roll("Std", weighted)/(roll("Mean", weighted)+1e-12),
                     "VSUMP": vp, "VSUMN": vn, "VSUMD": vs}
            add(family+str(n), nodes[family])
    return tuple(entries)


def _regression(values, kind):
    valid = ~np.isnan(values)
    y = values[valid]
    x = np.arange(1, len(values)+1, dtype=float)[valid]
    if len(y) < 2: return np.nan
    xc, yc = x-x.mean(), y-y.mean()
    slope = np.dot(xc, yc)/np.dot(xc, xc)
    if kind == "Slope": return slope
    if kind == "Resi": return values[-1] - (y.mean()+slope*(len(values)-x.mean()))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.dot(xc, yc)**2/(np.dot(xc, xc)*np.dot(yc, yc))


def _evaluate(node, frame, cache):
    if not isinstance(node, _Node): return node
    if node in cache: return cache[node]
    op = node.op
    if op == "field": result = frame[node.args[0]]
    else:
        args = [_evaluate(a, frame, cache) for a in node.args]
        if op in _BINARY: result = _BINARY[op](*args)
        elif op == "Ref":
            result = (pd.Series(args[0].iloc[0], index=args[0].index)
                      if args[1] == 0 and len(args[0]) else args[0].shift(args[1]))
        elif op == "Abs": result = abs(args[0])
        elif op == "Log": result = np.log(args[0])
        elif op == "Greater": result = np.maximum(*args)
        elif op == "Less": result = np.minimum(*args)
        elif op == "Quantile": result = args[0].rolling(args[1], min_periods=1).quantile(args[2])
        elif op == "Corr":
            a, b, n = args
            ar, br = a.rolling(n, min_periods=1), b.rolling(n, min_periods=1)
            result = ar.corr(b).mask(np.isclose(ar.std(), 0, atol=2e-5) | np.isclose(br.std(), 0, atol=2e-5))
        else:
            a, n = args
            rolling = a.rolling(n, min_periods=1)
            if op in ("Slope", "Rsquare", "Resi"):
                result = rolling.apply(lambda x: _regression(x, op), raw=True)
                if op == "Rsquare": result = result.mask(np.isclose(rolling.std(), 0, atol=2e-5))
            elif op == "Rank": result = rolling.rank(pct=True)
            elif op in ("IdxMax", "IdxMin"):
                result = rolling.apply(lambda x: (x.argmax() if op == "IdxMax" else x.argmin())+1, raw=True)
            else: result = getattr(rolling, _ROLLING[op])()
    cache[node] = result
    return result


def compute(panel: pd.DataFrame, names: Sequence[str] | None = None, *, preset: str = "Alpha158") -> pd.DataFrame:
    """Compute selected trusted names, preserving requested column and input row order.

    Each symbol is evaluated independently in date order. A panel without symbol
    is treated as one instrument. Index labels need not be unique.
    """
    definitions = {d.name: d for d in catalog(preset)}
    selected = list(definitions) if names is None else list(names)
    if len(set(selected)) != len(selected): raise ValueError("Duplicate standard feature names")
    nodes = [definitions[name].node for name in selected]
    required = {field for node in nodes for field in node.input_fields}
    missing = required.difference(panel.columns)
    if missing: raise ValueError(f"Missing standard feature inputs: {sorted(missing)}")
    frame = panel.reset_index(drop=True)
    output = pd.DataFrame(np.nan, index=frame.index, columns=selected)
    groups = frame.groupby("symbol", sort=False, dropna=False) if "symbol" in frame else [(None, frame)]
    with np.errstate(divide="ignore", invalid="ignore"):
        for _, group in groups:
            if "date" in group: group = group.sort_values("date", kind="stable")
            cache = {}
            for name, node in zip(selected, nodes): output.loc[group.index, name] = _evaluate(node, group, cache).to_numpy()
    output.index = panel.index
    return output


def feature_subset(preset, fields):
    return [d.name for d in catalog(preset) if set(d.input_fields) <= set(fields)]


def partition_compute(panel, names, *, preset, symbols_per_partition):
    parts = []
    symbols = sorted(panel.symbol.unique())
    for offset in range(0, len(symbols), symbols_per_partition):
        part = panel.loc[panel.symbol.isin(symbols[offset:offset + symbols_per_partition])]
        parts.append(compute(part, names, preset=preset))
    return pd.concat(parts).reindex(panel.index)
