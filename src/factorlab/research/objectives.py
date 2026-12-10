"""Frozen research-only metric preferences; no optimizer or execution callbacks."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math

import numpy as np

from factorlab.evaluation.overfitting import SearchEvidence
from factorlab.research.parameter_surface import Candidate, METRICS, SurfaceContext, homogeneous


def nondominated(vectors):
    """Indices of non-dominated rows; each column is a loss to minimize."""
    vectors = np.asarray(vectors, dtype=float)
    if vectors.ndim != 2 or not np.isfinite(vectors).all():
        raise ValueError('finite two-dimensional objective matrix required')
    return [i for i, row in enumerate(vectors)
            if not np.any(np.all(vectors <= row, axis=1) & np.any(vectors < row, axis=1))]


@dataclass(frozen=True)
class ObjectiveTerm:
    """Dimensionless utility = direction * (transform(value) - center) / scale.

    Scales are declared before selection, never estimated from Test. Weight is
    a nonnegative preference coefficient. beta/correlation penalties normally
    use absolute=True so negative exposure is not rewarded automatically.
    """
    metric: str
    direction: int
    unit: str
    scale: float = 1.
    center: float = 0.
    weight: float = 1.
    absolute: bool = False

    def __post_init__(self):
        if self.metric not in METRICS or self.unit != METRICS[self.metric][0]:
            raise ValueError('known metric and exact declared unit required')
        if self.direction not in (-1, 1) or isinstance(self.direction, bool):
            raise ValueError('direction must be -1 or +1')
        if (not all(math.isfinite(v) for v in (self.scale, self.center, self.weight))
                or self.scale <= 0 or self.weight <= 0):
            raise ValueError('finite center, positive scale and weight required')

    def utility(self, value):
        return self.direction * ((abs(value) if self.absolute else value) - self.center) / self.scale


@dataclass(frozen=True)
class MetricConstraint:
    metric: str
    minimum: float | None = None
    maximum: float | None = None
    absolute: bool = False

    def __post_init__(self):
        if self.metric not in METRICS or (self.minimum is None and self.maximum is None):
            raise ValueError('known constrained metric and at least one bound required')
        if any(v is not None and not math.isfinite(v) for v in (self.minimum, self.maximum)):
            raise ValueError('finite constraint bounds required')
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError('unordered constraint bounds')


@dataclass(frozen=True)
class FrozenObjective:
    """Bind one validation/train context, candidate set and objective before selection.

    Candidate tuple order is the compatibility-preserving tie break. Pareto
    representative minimizes worst normalized loss to the frozen origin, then
    sum loss, then declared order. It is not selected by looking at Test.
    """
    objective_id: str
    candidate_declarations: tuple[Candidate, ...]
    context: SurfaceContext
    terms: tuple[ObjectiveTerm, ...]
    constraints: tuple[MetricConstraint, ...] = ()
    mode: str = 'SCALAR'

    def __post_init__(self):
        for name in ('candidate_declarations', 'terms', 'constraints'):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        if self.context.role not in {'TRAIN', 'VALIDATION'}:
            raise ValueError('Test and historical reuse cannot select research objectives')
        if not self.objective_id:
            raise ValueError('frozen objective identity required')
        if not self.candidate_ids or len(set(self.candidate_ids)) != len(self.candidate_ids):
            raise ValueError('nonempty unique declared candidates required')
        if (len({c.strategy_id for c in self.candidate_declarations}) != 1
                or any(c.purpose != 'SEARCH' for c in self.candidate_declarations)):
            raise ValueError('one strategy and formal SEARCH declarations required')
        if not self.terms or len({t.metric for t in self.terms}) != len(self.terms):
            raise ValueError('nonempty unique objective metrics required')
        if self.mode not in {'SCALAR', 'PARETO'}:
            raise ValueError('SCALAR or PARETO mode required')

    @property
    def candidate_ids(self):
        return tuple(c.candidate_id for c in self.candidate_declarations)

    def to_dict(self):
        return dict(objective_id=self.objective_id, context=asdict(self.context),
                    candidates=[dict(strategy_id=c.strategy_id, candidate_id=c.candidate_id,
                        coordinates=dict(c.coordinates), purpose=c.purpose) for c in self.candidate_declarations],
                    terms=[asdict(t) for t in self.terms],
                    constraints=[asdict(c) for c in self.constraints], mode=self.mode)

    @property
    def identity(self):
        return hashlib.sha256(json.dumps(self.to_dict(), sort_keys=True, allow_nan=False).encode()).hexdigest()

    def select(self, rows):
        rows = homogeneous(rows)
        if rows[0].context != self.context:
            raise ValueError('input differs from frozen selection context')
        by_id = {r.candidate.candidate_id: r for r in rows}
        if set(by_id) != set(self.candidate_ids):
            raise ValueError('complete frozen candidate panel required, including failures')
        if any(r.candidate.purpose != 'SEARCH' for r in rows):
            raise ValueError('diagnostic candidates cannot enter formal selection')
        if any(by_id[c.candidate_id].candidate != c for c in self.candidate_declarations):
            raise ValueError('candidate parameters or strategy differ from frozen declarations')
        scores, components, rejected = {}, {}, {}
        for identifier in self.candidate_ids:
            row = by_id[identifier]
            reasons = []
            for constraint in self.constraints:
                value = row.value(constraint.metric)
                if value.status != 'OK':
                    reasons.append(constraint.metric + ': ' + value.reason)
                    continue
                x = abs(value.value) if constraint.absolute else value.value
                if ((constraint.minimum is not None and x < constraint.minimum)
                        or (constraint.maximum is not None and x > constraint.maximum)):
                    reasons.append(constraint.metric + ': infeasible constraint')
            values = {}
            for term in self.terms:
                value = row.value(term.metric)
                if value.status != 'OK':
                    reasons.append(term.metric + ': ' + value.reason)
                else:
                    component = term.weight * term.utility(value.value)
                    if not math.isfinite(component):
                        reasons.append(term.metric + ': nonfinite normalized utility')
                    else:
                        values[term.metric] = component
            if not reasons and not math.isfinite(sum(values.values())):
                reasons.append('nonfinite composite score')
            if reasons:
                rejected[identifier] = reasons
            else:
                components[identifier] = values
                scores[identifier] = sum(values.values())
        ids = list(scores)
        front = []
        selected = None
        if ids:
            if self.mode == 'SCALAR':
                selected = max(ids, key=scores.__getitem__)
            else:
                losses = [[-components[k][t.metric] for t in self.terms] for k in ids]
                front = [ids[i] for i in nondominated(losses)]
                selected = min(front, key=lambda k: (max(-v for v in components[k].values()),
                                                     -scores[k], self.candidate_ids.index(k)))
        return dict(objective=self.to_dict(), objective_identity=self.identity,
                    selected_id=selected, status='SELECTED' if selected else 'NO_VALID_CANDIDATE',
                    scores=scores, components=components, rejected=rejected, pareto_front=front,
                    input_receipts={k: by_id[k].source_receipt for k in self.candidate_ids})


def objective_search_evidence(objectives, rows, *, search_id, scope):
    """Declare candidate × objective/weight trials, including every failed attempt.

    This family is deliberately conservative: identical return paths under
    different preference declarations still count as attempted trials. Do not
    use this function to omit previously tried declarations. Diagnostic-only
    accounts are recorded but never counted as selectable. A caller reporting
    return-panel diagnostics uses ``trial_panel`` on the same evidence.
    """
    objectives = tuple(objectives)
    if not objectives or len({o.objective_id for o in objectives}) != len(objectives):
        raise ValueError('unique complete objective family required')
    rows = homogeneous(rows)
    by_id = {r.candidate.candidate_id: r for r in rows}
    formal = tuple(r for r in rows if r.candidate.purpose == 'SEARCH')
    records = []
    for objective in objectives:
        result = objective.select(formal)
        for identifier in objective.candidate_ids:
            row = by_id[identifier]
            reason = '; '.join(result['rejected'].get(identifier, ()))
            status = ('COMPLETED' if not reason else
                      'FAILED' if row.status == 'FAILED' else 'NOT_COMPUTABLE')
            record = dict(candidate_id=json.dumps([objective.objective_id, identifier]),
                          selectable=True, status=status, base_candidate_id=identifier,
                          objective_identity=objective.identity, parameters=dict(row.candidate.coordinates))
            if reason:
                record['reason'] = reason
            records.append(record)
    for row in rows:
        if row.candidate.purpose == 'DIAGNOSTIC':
            record = dict(candidate_id=json.dumps(['DIAGNOSTIC', row.candidate.candidate_id]),
                          selectable=False, status='COMPLETED' if row.status == 'COMPLETED' else 'FAILED',
                          base_candidate_id=row.candidate.candidate_id,
                          parameters=dict(row.candidate.coordinates))
            if row.status != 'COMPLETED':
                record['reason'] = row.reason
            records.append(record)
    ctx = rows[0].context
    return SearchEvidence(search_id=search_id, scope=scope, return_definition='net daily account return',
        cost_definition=ctx.cost_definition, window_id=ctx.window_id, window_role=ctx.role,
        candidates=tuple(records), source_receipts={k: r.source_receipt for k, r in by_id.items()})


def trial_panel(search, returns):
    """Expand existing net-return columns to the exact selectable trial ledger."""
    import pandas as pd
    columns = {}
    for record in search.candidates:
        if record['selectable']:
            key = record['base_candidate_id']
            columns[record['candidate_id']] = returns[key] if key in returns else pd.Series(float('nan'), index=returns.index)
    return pd.DataFrame(columns, index=returns.index)
