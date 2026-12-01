"""Counterexample-based proofs over explicit observation assumptions."""
from dataclasses import dataclass, asdict
from datetime import datetime
from itertools import combinations

from .expressions import Predicate, atoms


RELATIONS = ('Equivalent', 'Complementary', 'Implies', 'MutuallyExclusive', 'Exhaustive', 'Partition')


@dataclass(frozen=True)
class Proof:
    relation: str
    status: str
    formal_expression: str
    assumptions: tuple
    rule_refs: tuple
    counterexample: dict | None = None
    reason: str | None = None
    semantic_status: str = 'UNCONFIRMED'
    history_status: str = 'NOT_CHECKED'

    def to_dict(self):
        return asdict(self)


class LogicContext:
    """One SMT universe. Cumulative monotonicity is an explicit modeling assumption."""

    def __init__(self, expressions, premises=(), *, cumulative_monotonicity=False, timeout_ms=10000):
        import z3
        self.z3 = z3
        self.expressions = tuple(expressions)
        self.premises = tuple(premises)
        self.variables = {}
        self.observations = {}
        self.assumptions = []
        self.solver = z3.Solver()
        self.solver.set(timeout=timeout_ms)
        for expression in (*self.expressions, *self.premises):
            for atom in atoms(expression):
                obs = atom.observation
                if obs.key not in self.variables:
                    constructor = (z3.Bool if obs.mode == 'cumulative' else z3.String if obs.mode == 'category'
                                   else z3.Int if obs.mode == 'count' else z3.Real)
                    self.variables[obs.key] = constructor(obs.key)
                    self.observations[obs.key] = obs
                    if (obs.mode == 'cumulative' and datetime.fromisoformat(obs.start) == datetime.fromisoformat(obs.end)
                            and not (obs.start_inclusive and obs.end_inclusive)):
                        self.solver.add(z3.Not(self.variables[obs.key]))
                        self.assumptions.append('Empty cumulative window cannot contain an occurrence: ' + obs.key)
        if cumulative_monotonicity:
            for a, b in combinations(self.observations.values(), 2):
                if a.mode != 'cumulative' or b.mode != 'cumulative' or a.process != b.process:
                    continue
                for earlier, later in ((a, b), (b, a)):
                    outer_start, inner_start = map(datetime.fromisoformat, (later.start, earlier.start))
                    inner_end, outer_end = map(datetime.fromisoformat, (earlier.end, later.end))
                    start_contains = (outer_start < inner_start or outer_start == inner_start
                                      and (later.start_inclusive or not earlier.start_inclusive))
                    end_contains = (inner_end < outer_end or inner_end == outer_end
                                    and (later.end_inclusive or not earlier.end_inclusive))
                    if start_contains and end_contains:
                        self.solver.add(z3.Implies(self.variables[earlier.key], self.variables[later.key]))
                        self.assumptions.append('Cumulative occurrence persists under window inclusion: '
                                                + earlier.key + ' => ' + later.key)
        self.solver.add(*(self.compile(p) for p in self.premises))
        self.assumptions.extend(str(p) for p in self.premises)

    def compile(self, expression):
        z3 = self.z3
        if not isinstance(expression, Predicate):
            args = [self.compile(x) for x in expression.operands]
            return {'and': z3.And, 'or': z3.Or, 'not': z3.Not}[expression.operator](*args)
        x = self.variables[expression.observation.key]
        if expression.operator == 'occurred':
            return x
        if expression.operator == 'category':
            return x == z3.StringVal(expression.value)
        y = z3.RealVal(expression.value)
        return {'>': lambda: x > y, '>=': lambda: x >= y, '<': lambda: x < y,
                '<=': lambda: x <= y, '==': lambda: x == y, '!=': lambda: x != y}[expression.operator]()

    def assignment(self, model):
        return {key: str(model.eval(var, model_completion=True)) for key, var in self.variables.items()}

    def violation(self, relation):
        z3 = self.z3
        values = [self.compile(x) for x in self.expressions]
        if relation not in RELATIONS:
            raise ValueError('unsupported relation')
        if relation in ('Equivalent', 'Complementary', 'Implies') and len(values) != 2:
            raise ValueError('binary relation requires two expressions')
        if len(values) < 2:
            raise ValueError('relations require at least two expressions')
        overlap = z3.Or(*(z3.And(a, b) for a, b in combinations(values, 2)))
        gap = z3.Not(z3.Or(*values))
        if relation == 'Equivalent':
            return z3.Xor(*values)
        if relation == 'Complementary':
            return values[0] == values[1]
        if relation == 'Implies':
            return z3.And(values[0], z3.Not(values[1]))
        return {'MutuallyExclusive': overlap, 'Exhaustive': gap,
                'Partition': z3.Or(overlap, gap)}[relation]

    def prove(self, relation, *, rule_refs=(), semantic_status='UNCONFIRMED', history_status='NOT_CHECKED'):
        z3 = self.z3
        violation = self.violation(relation)
        metadata = dict(relation=relation, formal_expression=str(z3.Not(violation)),
                        assumptions=tuple(self.assumptions), rule_refs=tuple(rule_refs),
                        semantic_status=semantic_status, history_status=history_status)
        base = self.solver.check()
        if base != z3.sat:
            reason = 'INCONSISTENT_PREMISES' if base == z3.unsat else self.solver.reason_unknown()
            return Proof(status='UNKNOWN', reason=reason, **metadata)
        self.solver.push()
        self.solver.add(violation)
        result = self.solver.check()
        counterexample = self.assignment(self.solver.model()) if result == z3.sat else None
        reason = self.solver.reason_unknown() if result == z3.unknown else None
        self.solver.pop()
        return Proof(status='PROVED' if result == z3.unsat else 'DISPROVED' if result == z3.sat else 'UNKNOWN',
                     counterexample=counterexample, reason=reason, **metadata)

    def feasible_truth_states(self, *, max_states=4096):
        """Enumerate the complete Boolean projection, not samples of numeric observations."""
        if max_states < 1:
            raise ValueError('max_states must be positive')
        z3 = self.z3
        values = [self.compile(x) for x in self.expressions]
        states = []
        self.solver.push()
        while True:
            result = self.solver.check()
            if result != z3.sat:
                reason = self.solver.reason_unknown() if result == z3.unknown else None
                self.solver.pop()
                return dict(states=states, complete=result == z3.unsat and bool(states),
                            reason=reason or ('INCONSISTENT_PREMISES' if not states else None))
            if len(states) == max_states:
                self.solver.pop()
                return dict(states=states, complete=False, reason='STATE_LIMIT')
            model = self.solver.model()
            truth = tuple(z3.is_true(model.eval(value, model_completion=True)) for value in values)
            states.append(dict(truth=truth, witness=self.assignment(model)))
            self.solver.add(z3.Or(*(v != z3.BoolVal(t) for v, t in zip(values, truth))))
