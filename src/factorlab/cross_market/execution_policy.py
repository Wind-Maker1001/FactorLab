"""Opt-in offline execution constraints; volumes are declared in execution-share units."""
from dataclasses import dataclass
import math

import pandas as pd

from .contracts import ContractError, instant, session_date


@dataclass(frozen=True)
class OfflineExecutionPolicy:
    """Prior completed session volume, explicitly converted to each execution date's shares.

    ``volumes`` has execution_date, instrument_id, date (observed session),
    known_at, volume, source, and share_basis_date. share_basis_date must equal
    execution_date: callers must convert historical volume across share actions
    exactly once; the policy never applies split ratios.
    """
    volumes: pd.DataFrame
    slippage_bps: float = 0.
    participation: float = .01
    fill_ratio: float = 1.

    def __post_init__(self):
        if (not math.isfinite(self.slippage_bps) or not 0 <= self.slippage_bps < 10000
                or not 0 <= self.participation <= 1 or not 0 <= self.fill_ratio <= 1):
            raise ContractError('invalid offline execution friction')
        required = {'execution_date', 'instrument_id', 'date', 'known_at', 'volume', 'source', 'share_basis_date'}
        if required - set(self.volumes):
            raise ContractError('offline volume evidence missing: ' + str(required - set(self.volumes)))
        frame = self.volumes.copy(deep=True)
        for col in ('execution_date', 'date', 'share_basis_date'):
            frame[col] = frame[col].map(session_date)
        frame['known_at'] = frame.known_at.map(instant)
        if frame.duplicated(['execution_date', 'instrument_id']).any():
            raise ContractError('duplicate offline volume evidence')
        if (not frame.volume.map(lambda v: math.isfinite(v) and v >= 0).all()
                or frame.source.map(lambda s: not isinstance(s, str) or not s.strip()).any()):
            raise ContractError('invalid offline volume/source')
        if (frame.date >= frame.execution_date).any():
            raise ContractError('offline volume must be from a prior completed session')
        if (frame.share_basis_date != frame.execution_date).any():
            raise ContractError('volume share basis must explicitly match execution date')
        object.__setattr__(self, 'volumes', frame.set_index(['execution_date', 'instrument_id']))

    def evidence(self, adapter, day, iid, decision_at):
        try:
            row = self.volumes.loc[(day, iid)]
        except KeyError:
            raise ContractError('offline volume evidence missing for execution') from None
        execution_at = adapter.calendar.at(day, 'open')
        if decision_at is None:
            raise ContractError('offline execution requires explicit decision_at')
        decision_at = instant(decision_at)
        if decision_at >= execution_at:
            raise ContractError('decision_at must precede execution')
        if row.known_at > decision_at:
            raise ContractError('future volume known_at relative to decision_at')
        if row.date not in adapter.calendar.schedule.index:
            raise ContractError('volume observation is not a completed market session')
        completed_at = adapter.calendar.at(row.date, 'close')
        if completed_at > row.known_at or completed_at >= execution_at:
            raise ContractError('volume was not completed at known_at/execution')
        return row
