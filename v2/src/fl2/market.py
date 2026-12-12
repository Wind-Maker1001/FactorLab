"""One instrument's dated closes. Keys are UTC seconds on its session calendar."""
from bisect import bisect_right
from dataclasses import dataclass
from math import log


@dataclass(frozen=True)
class Close:
    event_time: int
    available_at: int
    revision: int
    price: float
    split: float = 1.


class History:
    def __init__(self, calendar, observations):
        self.calendar = calendar
        self.versions = {t: {} for t in calendar}
        for row in observations:
            revisions = self.versions[row.event_time]
            if revisions.setdefault(row.revision, row) != row:
                raise ValueError('conflicting observation revision')

    def window(self, cutoff, count):
        end = bisect_right(self.calendar, cutoff)
        if end <= count:
            raise ValueError('short history')
        returns = []
        previous = None
        for t in self.calendar[end-count-1:end]:
            versions = self.versions[t]
            row = max((r for r in versions.values() if r.available_at <= cutoff),
                      key=lambda r: r.revision, default=None)
            if row is None:
                raise ValueError('missing or not yet available')
            if not (0 < row.price < float('inf') and 0 < row.split < float('inf')):
                raise ValueError('invalid observation')
            if previous is not None:
                returns.append(100 * log(row.price * row.split / previous))
            previous = row.price
        return returns
