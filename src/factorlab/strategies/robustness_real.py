"""Pinned D01 consumption and private independent-account research artifacts."""
import json
from pathlib import Path

import pandas as pd



def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def freeze(configuration, adapter):
    """Determine eligibility from coverage only, before consuming any returns."""
    windows, exclusions = [], []
    sessions = pd.DatetimeIndex(sorted(adapter.bars.date.unique()))
    for industry, symbols in configuration['candidates'].items():
        for symbol in symbols:
            entry = next(r for r in adapter.quality['securities'] if r['symbol'] == symbol)
            for year in configuration['years']:
                start, end, warmup = f'{year}-01-01', f'{year}-12-31', f'{year-1}-01-01'
                required = sessions[(sessions >= warmup) & (sessions <= end)]
                prior = required[required.year == year-1]
                research = required[required.year == year]
                eligible = len(prior) >= 50 and len(research) >= 240 and any(
                    r['start'] <= str(required[0].date()) and str(required[-1].date()) <= r['end']
                    for r in entry['intervals'])
                row = dict(symbol=symbol, industry=industry, year=year, start=start, end=end, warmup_start=warmup)
                if eligible:
                    row.update(query_start=str(required[0].date()), query_end=str(required[-1].date()))
                    windows.append(row)
                else:
                    exclusions.append(dict(**row, reason='MISSING_PREVIOUS_YEAR_WARMUP' if len(prior) < 50 else 'REJECTED_SESSION_IN_WARMUP_OR_RESEARCH'))
    return windows, exclusions


