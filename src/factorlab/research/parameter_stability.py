"""Topology-aware local diagnostics, not evidence of out-of-sample validity."""
from __future__ import annotations

from dataclasses import dataclass
import math

from factorlab.research.parameter_surface import homogeneous


@dataclass(frozen=True)
class ParameterAxis:
    """Declared axis graph; absent levels never create shortcut edges.

    Numeric scale has units of the transformed coordinate. Categorical links
    report discrete contrasts, not derivatives. Null coordinates are inactive.
    ``links`` explicitly defines discontinuities and category transitions;
    None means consecutive declared numeric levels, never categorical adjacency.
    """
    name: str
    levels: tuple
    kind: str = 'NUMERIC'
    scale: float = 1.
    transform: str = 'LINEAR'
    links: tuple[tuple, ...] | None = None

    def __post_init__(self):
        object.__setattr__(self, 'levels', tuple(self.levels))
        if self.links is not None:
            object.__setattr__(self, 'links', tuple(tuple(p) for p in self.links))
        if not self.name or not self.levels or None in self.levels or len(set(self.levels)) != len(self.levels):
            raise ValueError('unique active axis levels required')
        if self.kind not in {'NUMERIC', 'CATEGORICAL'} or self.transform not in {'LINEAR', 'LOG'}:
            raise ValueError('invalid axis kind or transform')
        if not math.isfinite(self.scale) or self.scale <= 0:
            raise ValueError('positive transformed-axis scale required')
        if self.kind == 'NUMERIC':
            values = [self.coordinate(v) for v in self.levels]
            if values != sorted(values) or len(set(values)) != len(values):
                raise ValueError('ordered numeric levels required')
        elif self.links is None or self.transform != 'LINEAR':
            raise ValueError('categorical transitions must be explicit, without log transform')
        for pair in self.edges:
            if len(pair) != 2 or pair[0] == pair[1] or any(v not in self.levels for v in pair):
                raise ValueError('axis link endpoints must be distinct declared levels')
            if self.kind == 'NUMERIC':
                distance = abs(self.coordinate(pair[0]) - self.coordinate(pair[1])) / self.scale
                if not math.isfinite(distance) or distance <= 0:
                    raise ValueError('normalized edge distance must be finite and positive')

    def coordinate(self, value):
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
            raise ValueError('finite real numeric level required')
        if self.transform == 'LOG':
            if value <= 0:
                raise ValueError('positive log-axis levels required')
            return math.log(value)
        return float(value)

    @property
    def edges(self):
        return self.links if self.links is not None else tuple(zip(self.levels, self.levels[1:]))


@dataclass(frozen=True)
class StabilityRule:
    """Stable iff utility floor, worst sensitivity/decay and coverage all pass.

    Numeric sensitivity is |u_i-u_j| / (|T(x_i)-T(x_j)|/scale).
    Category sensitivity is |u_i-u_j|, a separate threshold in metric units.
    Decay is max_j(max(0,u_i-u_j)), in oriented metric units. Missing/failed
    neighbors count against coverage, never as zero sensitivity. Regions are
    connected components of the passing induced graph with minimum size >= 2.
    """
    metric: str
    direction: int
    minimum_utility: float
    max_sensitivity: float
    max_decay: float
    max_category_contrast: float
    minimum_coverage: float = 1.
    minimum_region_size: int = 2

    def __post_init__(self):
        if not self.metric or self.direction not in (-1, 1):
            raise ValueError('metric and direction required')
        if not all(math.isfinite(v) for v in (self.minimum_utility, self.max_sensitivity,
                    self.max_decay, self.max_category_contrast, self.minimum_coverage)):
            raise ValueError('finite stability thresholds required')
        if min(self.max_sensitivity, self.max_decay, self.max_category_contrast) < 0:
            raise ValueError('nonnegative local thresholds required')
        if not 0 < self.minimum_coverage <= 1 or self.minimum_region_size < 2:
            raise ValueError('positive coverage and region size >= 2 required')


def adjacency(candidates, axes):
    """Single-active-axis adjacency; conditional branches never auto-connect."""
    axes = tuple(axes)
    if not axes or len({a.name for a in axes}) != len(axes):
        raise ValueError('unique axes required')
    names = {a.name for a in axes}
    candidates = tuple(candidates)
    ids = [c.candidate_id for c in candidates]
    if len(ids) != len(set(ids)):
        raise ValueError('unique candidate IDs required')
    seen = set()
    for candidate in candidates:
        coords = candidate.coordinates
        if set(coords) != names:
            raise ValueError('every declared axis required, null for inactive parameters')
        for axis in axes:
            if coords[axis.name] is not None and coords[axis.name] not in axis.levels:
                raise ValueError('coordinate outside declared axis levels')
        key = tuple(coords[a.name] for a in axes)
        if key in seen:
            raise ValueError('duplicate coordinates require distinct surfaces')
        seen.add(key)
    by_coordinate = {tuple(c.coordinates[a.name] for a in axes): c for c in candidates}
    axis_neighbors = {}
    for axis in axes:
        neighbors = {value: {} for value in axis.levels}
        for a, b in axis.edges:
            distance = abs(axis.coordinate(a)-axis.coordinate(b))/axis.scale if axis.kind == 'NUMERIC' else None
            neighbors[a][b] = distance
            neighbors[b][a] = distance
        axis_neighbors[axis.name] = neighbors
    graph = {c.candidate_id: [] for c in candidates}
    for candidate in candidates:
        coordinates = tuple(candidate.coordinates[a.name] for a in axes)
        for i, axis in enumerate(axes):
            value = coordinates[i]
            if value is None:
                continue
            for other, distance in axis_neighbors[axis.name][value].items():
                target = by_coordinate.get(coordinates[:i] + (other,) + coordinates[i+1:])
                if target is not None:
                    graph[candidate.candidate_id].append(dict(candidate_id=target.candidate_id,
                        axis=axis.name, kind=axis.kind, distance=distance))
    return graph


def diagnose_stability(rows, axes, rule):
    """Return local values, connected stable regions, peak and deterministic representative."""
    rows = homogeneous(rows)
    axes = tuple(axes)
    purposes = {r.candidate.purpose for r in rows}
    if len(purposes) != 1:
        raise ValueError('formal and diagnostic surfaces must be diagnosed separately')
    graph = adjacency([r.candidate for r in rows], axes)
    utilities = {r.candidate.candidate_id: rule.direction * r.value(rule.metric).value
                 for r in rows if r.value(rule.metric).status == 'OK'}
    diagnostics = {}
    eligible = set()
    for row in rows:
        key = row.candidate.candidate_id
        neighbors = graph[key]
        valid = [edge for edge in neighbors if edge['candidate_id'] in utilities]
        coverage = len(valid) / len(neighbors) if neighbors else 0.
        if key not in utilities:
            diagnostics[key] = dict(status='NOT_COMPUTABLE', reason=row.value(rule.metric).reason,
                                    coverage=coverage, declared_neighbors=len(neighbors))
            continue
        u = utilities[key]
        numeric = [abs(u - utilities[e['candidate_id']]) / e['distance'] for e in valid if e['kind'] == 'NUMERIC']
        categorical = [abs(u - utilities[e['candidate_id']]) for e in valid if e['kind'] == 'CATEGORICAL']
        decay = max((max(0., u - utilities[e['candidate_id']]) for e in valid), default=None)
        sensitivity = max(numeric) if numeric else None
        contrast = max(categorical) if categorical else None
        passes = (bool(valid) and coverage >= rule.minimum_coverage and u >= rule.minimum_utility
                  and (sensitivity is None or sensitivity <= rule.max_sensitivity)
                  and (contrast is None or contrast <= rule.max_category_contrast)
                  and decay <= rule.max_decay)
        diagnostics[key] = dict(status='OK' if valid else 'NO_VALID_NEIGHBORS', utility=u,
            coverage=coverage, declared_neighbors=len(neighbors), valid_neighbors=len(valid),
            numeric_sensitivity=sensitivity, category_contrast=contrast, local_decay=decay,
            neighborhood_floor=min([u] + [utilities[e['candidate_id']] for e in valid]),
            passes_local_rule=passes)
        if passes:
            eligible.add(key)
    regions = []
    while eligible:
        seed = min(eligible)
        eligible.remove(seed)
        component, stack = [seed], [seed]
        while stack:
            key = stack.pop()
            for edge in graph[key]:
                other = edge['candidate_id']
                if other in eligible:
                    eligible.remove(other)
                    component.append(other)
                    stack.append(other)
        if len(component) >= rule.minimum_region_size:
            regions.append(sorted(component))
    stable = [k for region in regions for k in region]
    representative = min(stable, key=lambda k: (-diagnostics[k]['neighborhood_floor'],
                         diagnostics[k]['local_decay'], k)) if stable and purposes == {'SEARCH'} else None
    peak = min(utilities, key=lambda k: (-utilities[k], k)) if utilities else None
    from dataclasses import asdict
    return dict(rule=asdict(rule), axes=[asdict(a) for a in axes], context=asdict(rows[0].context),
                strategy_id=rows[0].candidate.strategy_id, purpose=rows[0].candidate.purpose,
                coordinates={r.candidate.candidate_id: dict(r.candidate.coordinates) for r in rows},
                adjacency=graph, diagnostics=diagnostics, regions=regions,
                peak_id=peak, representative_id=representative,
                interpretation='local stability is not out-of-sample validity')


def cross_window_stability(diagnostics):
    """Same declared coordinate universe across windows; no missing-window imputation."""
    diagnostics = tuple(diagnostics)
    if len(diagnostics) < 2:
        raise ValueError('at least two windows required')
    first = diagnostics[0]
    ids = list(first['coordinates'])
    window_ids = [d['context']['window_id'] for d in diagnostics]
    if len(set(window_ids)) != len(window_ids):
        raise ValueError('distinct windows required')
    for d in diagnostics:
        if any(d[k] != first[k] for k in ('strategy_id', 'purpose', 'coordinates', 'axes', 'rule')):
            raise ValueError('same strategy, coordinates, topology and rule required')
        for key in ('dataset_id', 'cost_definition', 'benchmark_id', 'periods_per_year', 'role', 'market_state', 'qualification'):
            if d['context'][key] != first['context'][key]:
                raise ValueError('cross-window comparison context differs: ' + key)
    stable = [set(k for region in d['regions'] for k in region) for d in diagnostics]
    union, intersection = set.union(*stable), set.intersection(*stable)
    return dict(window_ids=window_ids,
        stable_frequency={k: sum(k in s for s in stable) / len(stable) for k in ids},
        region_jaccard=len(intersection) / len(union) if union else None,
        jaccard_reason='' if union else 'no stable region in any window',
        local_decay={k: [d['diagnostics'][k].get('local_decay') for d in diagnostics] for k in ids})


def validate_protocol(spec, source_spec, folds):
    """Require exact source candidates and Test after every inspected validation window."""
    import pandas as pd
    from factorlab.research.multi_mechanism_signals import candidates as signal_definitions
    definitions = {d['id']: d for d in signal_definitions()}
    expected = dict(grid=[dict(id=str(v), entry_factor=v) for v in source_spec['grid_entry_factors']],
        signal=[dict(id=k, horizon_multiplier=definitions[k]['short_hours']/24)
                for k in source_spec['signal_candidates']])
    if spec['candidates'] != expected or spec['diagnostic_candidates']:
        raise ValueError('demonstration requires exact source fixed candidates and no extra diagnostics')
    if any(definitions[k]['long_hours']/168 != definitions[k]['short_hours']/24
           for k in source_spec['signal_candidates']):
        raise ValueError('signal definitions do not have a common horizon multiplier')
    selected = spec['validation_sources']
    known = {f.fold_id for f in folds}
    if (len(set(selected)) != len(selected) or set(selected) != known
            or spec['selection_window'] not in selected):
        raise ValueError('exact uniquely declared source windows required')
    test_start, test_end = map(pd.Timestamp, spec['test'])
    if not test_start < test_end or any(f.validation_end > test_start for f in folds):
        raise ValueError('Test must follow every inspected validation window')
