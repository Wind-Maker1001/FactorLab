"""Interval-censored opportunity episodes; missing observations break continuity."""
from dataclasses import asdict, dataclass
from datetime import timedelta
from decimal import Decimal

from factorlab.trading.contracts import utc


@dataclass
class Episode:
    relation_id: str
    start: object
    last_positive: object
    prior_nonpositive: object
    group_id: str = ''
    next_nonpositive: object = None
    observations: int = 1
    left_censored: bool = True
    right_censored: bool = True

    def to_dict(self):
        result = asdict(self)
        result['observed_positive_span_seconds'] = (self.last_positive - self.start).total_seconds()
        result['bracketing_window_seconds'] = (
            (self.next_nonpositive - self.prior_nonpositive).total_seconds()
            if self.prior_nonpositive is not None and self.next_nonpositive is not None else None)
        return result


class Episodes:
    def __init__(self, max_gap: timedelta):
        if max_gap <= timedelta(0):
            raise ValueError('positive observation gap required')
        self.max_gap = max_gap
        self.open, self.previous, self.finished = {}, {}, []
        self.active_groups = {}
        self.group_sequence = 0

    def observe(self, relation_id, at, edge: Decimal | None):
        utc(at)
        prior = self.previous.get(relation_id)
        if prior and at <= prior[0]:
            raise ValueError('observations must have strictly increasing times per relation')
        gap = prior is None or at - prior[0] > self.max_gap
        current = self.open.get(relation_id)
        if current and (gap or edge is None):
            self.finished.append(self.open.pop(relation_id))
            current = None
        if edge is not None and edge > 0:
            if current:
                current.last_positive = at
                current.observations += 1
            else:
                bounded = not gap and prior[1] is not None and prior[1] <= 0
                if relation_id not in self.active_groups:
                    self.group_sequence += 1
                    self.active_groups[relation_id] = f'{relation_id}:{self.group_sequence}'
                self.open[relation_id] = Episode(relation_id, at, at,
                    prior[0] if bounded else None, group_id=self.active_groups[relation_id],
                    left_censored=not bounded)
        elif current and edge is not None:
            current.next_nonpositive = at
            current.right_censored = False
            self.finished.append(self.open.pop(relation_id))
        if edge is not None and edge <= 0:
            self.active_groups.pop(relation_id, None)
        self.previous[relation_id] = at, edge

    def results(self):
        return [episode.to_dict() for episode in [*self.finished, *self.open.values()]]
