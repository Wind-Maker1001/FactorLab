"""Small settlement predicates; observation identity includes source and time semantics."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Mapping
import json


@dataclass(frozen=True)
class Observation:
    subject: str
    action: str
    source: str
    criterion: str
    mode: str
    start: str
    end: str
    start_inclusive: bool = True
    end_inclusive: bool = True

    def __post_init__(self):
        if self.mode not in ('snapshot', 'count', 'cumulative', 'category'):
            raise ValueError('unknown observation mode')
        if not all((self.subject, self.action, self.source, self.criterion)):
            raise ValueError('observation identity must be explicit')
        for value in (self.start, self.end):
            if datetime.fromisoformat(value).utcoffset() is None:
                raise ValueError('observation times require timezone offsets')
        if datetime.fromisoformat(self.start) > datetime.fromisoformat(self.end):
            raise ValueError('reversed time range')

    @property
    def key(self):
        def utc(value):
            from datetime import timezone
            return datetime.fromisoformat(value).astimezone(timezone.utc).isoformat()
        return json.dumps([self.subject, self.action, self.source, self.criterion,
                           self.mode, utc(self.start), utc(self.end), self.start_inclusive,
                           self.end_inclusive], separators=(',', ':'))

    @property
    def process(self):
        return self.subject, self.action, self.source, self.criterion


@dataclass(frozen=True)
class Predicate:
    observation: Observation
    operator: str
    value: str

    def __post_init__(self):
        if self.operator not in ('>', '>=', '<', '<=', '==', '!=', 'occurred', 'category'):
            raise ValueError('unsupported comparison')
        if self.operator == 'occurred' and self.observation.mode != 'cumulative':
            raise ValueError('occurred requires cumulative semantics')
        if self.operator == 'category' and self.observation.mode != 'category':
            raise ValueError('category predicate requires categorical observation')
        if self.operator not in ('occurred', 'category'):
            if self.observation.mode not in ('snapshot', 'count') or not Decimal(self.value).is_finite():
                raise ValueError('numeric predicates require finite snapshot values')


@dataclass(frozen=True)
class Junction:
    operator: str
    operands: tuple

    def __post_init__(self):
        if self.operator not in ('and', 'or', 'not') or not self.operands:
            raise ValueError('invalid logical junction')
        if self.operator == 'not' and len(self.operands) != 1:
            raise ValueError('NOT takes one operand')


def parse_expression(raw: Mapping):
    """Parse explicit structured predicates, never infer settlement semantics from titles."""
    if raw['operator'] in ('and', 'or', 'not'):
        return Junction(raw['operator'], tuple(parse_expression(x) for x in raw['operands']))
    return Predicate(Observation(**raw['observation']), raw['operator'], str(raw.get('value', '')))


def atoms(expression):
    if isinstance(expression, Predicate):
        return (expression,)
    return tuple(a for child in expression.operands for a in atoms(child))


def evaluate(expression, observations):
    """Independent concrete evaluator for finite-domain checks."""
    if isinstance(expression, Junction):
        values = [evaluate(x, observations) for x in expression.operands]
        return all(values) if expression.operator == 'and' else any(values) if expression.operator == 'or' else not values[0]
    value = observations[expression.observation.key]
    if expression.operator == 'occurred':
        return bool(value)
    if expression.operator == 'category':
        return value == expression.value
    x, y = Decimal(str(value)), Decimal(expression.value)
    return {'>': x > y, '>=': x >= y, '<': x < y, '<=': x <= y,
            '==': x == y, '!=': x != y}[expression.operator]
