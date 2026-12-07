"""Explicit retrospective clock projection, never original knowledge evidence."""
import re

import pandas as pd

from factorlab.cross_market.contracts import instant


def validate_provenance(value, data):
    """Require an explicit historical-only qualification and immutable sources."""
    required = {'schema_version', 'source_id', 'data_version', 'clock_policy',
                'universe_policy', 'independent_prospective', 'source_receipts'}
    if set(value) != required or value['schema_version'] != 1:
        raise ValueError('historical provenance schema mismatch')
    if (value['source_id'] != data['source_id'] or value['data_version'] != data['data_version'] or
            value['clock_policy'] != 'EX_POST_SESSION_RECONSTRUCTION' or
            value['universe_policy'] != 'FIXED_RETROSPECTIVE_SAMPLE' or
            value['independent_prospective'] is not False):
        raise ValueError('historical provenance must bind retrospective-only source and clock policy')
    if not value['source_receipts'] or any(
            not isinstance(name, str) or not name or not isinstance(digest, str) or
            not re.fullmatch('[0-9a-f]{64}', digest)
            for name, digest in value['source_receipts'].items()):
        raise ValueError('historical source receipt hashes required')
    return value


def project_clocks(frame, kind, calendar):
    """Project recorded replay clocks on a copy, retaining actual acquisition clocks.

    Bars reconstruct exactly the formal session close; actions reconstruct the
    effective session open. Identity metadata is explicitly ex-post, not a PIT
    universe. This does not establish that a source action ledger is complete.
    """
    if not {'available_at', 'replay_available_at'} <= set(frame):
        raise ValueError('historical reuse requires actual and replay availability clocks: ' + kind)
    projected = frame.copy()
    actual = pd.to_datetime([instant(value) for value in frame.available_at], utc=True)
    replay = pd.to_datetime([instant(value) for value in frame.replay_available_at], utc=True)
    if actual.isna().any() or replay.isna().any():
        raise ValueError('historical availability clocks cannot be missing')
    if kind in {'bars', 'actions'}:
        labels = pd.to_datetime(frame['date' if kind == 'bars' else 'effective_date'])
        expected = pd.DatetimeIndex(calendar.schedule.loc[labels, 'close' if kind == 'bars' else 'open'])
        if not replay.equals(expected):
            raise ValueError('historical replay clock differs from formal session ' + kind)
    elif kind != 'securities':
        raise ValueError('unsupported historical clock projection')
    projected['actual_available_at'] = actual
    projected['available_at'] = replay
    return projected
