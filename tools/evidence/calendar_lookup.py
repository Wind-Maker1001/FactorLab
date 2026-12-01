"""Compare equivalent calendar membership paths with identical civil-date inputs."""
import argparse
import json
from pathlib import Path
from statistics import median
from time import perf_counter

import pandas as pd

from factorlab.cross_market.contracts import session_date
from factorlab.integrations.alpaca.market_data.sessions import AlpacaSessionCalendar


def compare():
    calendar = AlpacaSessionCalendar([
        dict(date=str(day.date()), open='09:30', close='16:00')
        for day in pd.bdate_range('2025-01-01', '2026-11-27')
    ], coverage_start='2025-01-01', coverage_end='2026-11-29')
    days = list(pd.date_range('2025-01-01', '2026-11-29')) * 10

    def previous(day):
        calendar.sessions(day, day)
        return session_date(day) in calendar.schedule.index

    expected = [previous(day) for day in days]
    results = []
    for name, lookup in [('before', previous), ('after', calendar.is_session)]:
        seconds = []
        for _ in range(3):
            start = perf_counter()
            actual = [lookup(day) for day in days]
            seconds.append(perf_counter() - start)
            assert actual == expected
        results.append(dict(variant=name, seconds=seconds, median_seconds=median(seconds)))
    return dict(scope='Isolated identical civil-date calendar membership workload; '
                      'not production strategy latency',
                lookups_per_run=len(days), repetitions=3, results=results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(compare(), indent=2) + '\n', encoding='utf-8')
