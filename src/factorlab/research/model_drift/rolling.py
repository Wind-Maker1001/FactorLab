"""Append-only diagnostic observations and date-based persistence."""
from dataclasses import asdict, dataclass
import json

import pandas as pd

from factorlab.experiments.maintenance import identity


DIMENSIONS = ('data_quality', 'covariate', 'performance')
STATES = dict(data_quality='DATA_QUALITY_ISSUE', covariate='DRIFT_DETECTED',
              performance='PERFORMANCE_DEGRADED')


def instant(value):
    value = pd.Timestamp(value)
    if pd.isna(value) or value.tzinfo is None:
        raise ValueError('Explicit timezone-aware information time required')
    return value.tz_convert('UTC')


@dataclass(frozen=True)
class AlertPolicy:
    """Thresholds are heuristic effect sizes, not significance levels.

    Persistence counts eligible distinct dates. Unknown observations retain an
    active condition; recovery requires consecutive eligible healthy dates.
    """
    window_days: int = 60
    min_days: int = 20
    min_assets: int = 10
    persistence: int = 3
    recovery: int = 3
    psi_threshold: float = .2
    missing_increase: float = .1
    coverage_floor: float = .8
    rank_ic_floor: float = 0.

    def __post_init__(self):
        for name in ('window_days', 'min_days', 'min_assets', 'persistence', 'recovery'):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(name + ' must be a positive integer')
        if self.min_days > self.window_days:
            raise ValueError('min_days exceeds window_days')
        import math
        for name in ('psi_threshold', 'missing_increase', 'coverage_floor', 'rank_ic_floor'):
            if isinstance(getattr(self, name), bool) or not math.isfinite(getattr(self, name)):
                raise ValueError('Finite numeric threshold required: ' + name)
        if (self.psi_threshold <= 0 or not 0 <= self.missing_increase <= 1
                or not 0 <= self.coverage_floor <= 1 or not -1 <= self.rank_ic_floor <= 1):
            raise ValueError('Invalid heuristic thresholds')


class DiagnosticHistory:
    """Immutable issued observations; late vintages create new observations.

    A revision of a date replaces its value only in the current as-known view;
    previously issued observation/result records remain unchanged on disk.
    """
    def __init__(self, reference_id, policy, observations=()):
        if not reference_id:
            raise ValueError('Frozen reference identity required')
        self.reference_id = reference_id
        self.policy = policy
        self._observations = []
        for observation in observations:
            self.append(observation)

    def append(self, observation):
        required = {'date', 'as_of', 'evidence_id', 'qualification', 'dimensions'}
        if set(observation) != required or set(observation['dimensions']) != set(DIMENSIONS):
            raise ValueError('Complete diagnostic observation required')
        date = pd.Timestamp(observation['date'])
        if pd.isna(date) or date.tzinfo is not None or date != date.normalize():
            raise ValueError('Normalized session date required')
        cutoff = instant(observation['as_of'])
        if date.date() > cutoff.date():
            raise ValueError('Observation date follows knowledge cutoff')
        if not observation['evidence_id'] or not observation['qualification']:
            raise ValueError('Evidence identity and qualification required')
        if any(type(v) not in (bool, type(None)) for v in observation['dimensions'].values()):
            raise ValueError('Dimension observations must be true, false or unknown')
        canonical = json.loads(json.dumps(dict(observation, date=date.strftime('%Y-%m-%d'),
                                               as_of=cutoff.isoformat()), allow_nan=False))
        key = identity(canonical)
        if any(identity(row) == key for row in self._observations):
            return self.result()
        if self._observations and cutoff < instant(self._observations[-1]['as_of']):
            raise ValueError('Append in knowledge-time order; use replay for historical insertion')
        same = [r for r in self._observations if r['date'] == canonical['date']
                and r['as_of'] == canonical['as_of']]
        if same:
            raise ValueError('Conflicting diagnostic evidence at same date and knowledge time')
        self._observations.append(canonical)
        return self.result()

    def result(self, *, as_of=None):
        cutoff = instant(as_of) if as_of is not None else None
        latest = {}
        for row in self._observations:
            if cutoff is None or instant(row['as_of']) <= cutoff:
                latest[row['date']] = row
        rows = [latest[key] for key in sorted(latest)]
        dimensions = {}
        for name in DIMENSIONS:
            active, bad, good, eligible = False, 0, 0, 0
            for row in rows:
                value = row['dimensions'][name]
                if value is None:
                    continue
                eligible += 1
                if value:
                    bad, good = bad + 1, 0
                    if bad >= self.policy.persistence:
                        active = True
                else:
                    good, bad = good + 1, 0
                    if good >= self.policy.recovery:
                        active = False
            current = rows[-1]['dimensions'][name] if rows else None
            status = (STATES[name] if active else 'INSUFFICIENT_DATA' if current is None
                      else 'WATCH' if bad else 'NORMAL')
            dimensions[name] = dict(status=status, active=active, bad_dates=bad,
                                    healthy_dates=good, eligible_dates=eligible,
                                    current_evidence='INSUFFICIENT_DATA' if current is None else 'OK')
        priority = ('DATA_QUALITY_ISSUE', 'PERFORMANCE_DEGRADED', 'DRIFT_DETECTED',
                    'WATCH', 'INSUFFICIENT_DATA', 'NORMAL')
        summary = next(s for s in priority if any(d['status'] == s for d in dimensions.values()))
        forward = {r['date'] for r in rows if r['qualification'] == 'NATURAL_TIME_FORWARD'}
        return dict(summary=summary, dimensions=dimensions, observation_dates=len(rows),
                    prospective_observation_days=len(forward), automatic_actions=False)

    def to_dict(self):
        return dict(schema='FACTORLAB_DRIFT_HISTORY_V1', reference_id=self.reference_id,
                    policy=asdict(self.policy), observations=json.loads(json.dumps(self._observations)))

    @classmethod
    def from_dict(cls, value):
        if value['schema'] != 'FACTORLAB_DRIFT_HISTORY_V1':
            raise ValueError('Unsupported diagnostic history schema')
        return cls(value['reference_id'], AlertPolicy(**value['policy']), value['observations'])
