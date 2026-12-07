"""Alpaca civil-date calendars, regular sessions, and injected-clock diagnostics.

Calendar rows contain ``date/open/close`` in New York local time. Coverage is
an explicit inclusive envelope, including holidays; no calendar is inferred.
"""
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Mapping

import pandas as pd

from factorlab.cross_market.calendar import SessionCalendar, TradingPhase, PhaseWindow
from factorlab.cross_market.contracts import ContractError, instant, session_date


class AlpacaSessionCalendar(SessionCalendar):
    def __init__(self, rows: Iterable[Mapping], *, coverage_start, coverage_end,
                 version: str = 'alpaca', phase_overrides=()):
        self.phase_overrides = tuple((row['venue'], instant(row['start']), instant(row['end']),
                                      TradingPhase(row['phase'])) for row in phase_overrides)
        for venue, opened, closed, _ in self.phase_overrides:
            if venue not in {'alpaca', 'ats', 'nms'} or opened >= closed:
                raise ContractError('invalid phase override')
        for index, (venue, opened, closed, _) in enumerate(self.phase_overrides):
            if any(other_venue == venue and opened < other_closed and other_open < closed
                   for other_venue, other_open, other_closed, _ in self.phase_overrides[:index]):
                raise ContractError('overlapping phase overrides')
        start, end = session_date(coverage_start), session_date(coverage_end)
        records = []
        self._settlement_dates = {}
        for row in rows:
            day = session_date(row['date'])
            if 'settlement_date' in row:
                self._settlement_dates[day] = session_date(row['settlement_date'])
            times = [pd.Timestamp(f"{day.date()} {row[key]}").tz_localize('America/New_York')
                     for key in ('open', 'close')]
            records.append((day, *times))
        schedule = pd.DataFrame(records, columns=['session', 'open', 'close']).set_index('session')
        super().__init__(schedule, 'US', 'America/New_York', version)
        if start > self.schedule.index[0] or end < self.schedule.index[-1] or start > end:
            raise ContractError('schedule outside coverage envelope')
        self._start, self._end = start, end

    def settlement_date(self, trading_date):
        """Return the broker calendar's settlement label, never an inferred cash state."""
        day = session_date(trading_date)
        if not self.is_session(day):
            raise ContractError('not a trading session')
        return self._settlement_dates.get(day)

    def day_bounds(self, trading_date):
        day = session_date(trading_date)
        if not self.is_session(day):
            raise ContractError('not a trading session')
        previous_civil_day = day - pd.Timedelta(days=1)
        return (pd.Timestamp(f'{previous_civil_day.date()} 20:00').tz_localize(self.timezone),
                pd.Timestamp(f'{day.date()} 20:00').tz_localize(self.timezone))

    def phase_at(self, at, *, venue='alpaca'):
        """Classify venue availability, not account permission or feed coverage."""
        if venue not in {'alpaca', 'ats', 'nms'}:
            raise ValueError('unsupported trading venue calendar')
        at = instant(at)
        local = at.tz_convert(self.timezone)
        civil = local.tz_localize(None).normalize()
        day = civil + pd.Timedelta(days=int(local.hour >= 20))
        start = pd.Timestamp(f'{(day - pd.Timedelta(days=1)).date()} 20:00').tz_localize(self.timezone)
        end = pd.Timestamp(f'{day.date()} 20:00').tz_localize(self.timezone)
        if day < self.coverage_start or day > self.coverage_end:
            return PhaseWindow(TradingPhase.UNKNOWN, start, end, None)
        if not self.is_session(day):
            return PhaseWindow(TradingPhase.CLOSED, start, end, None)
        four = pd.Timestamp(f'{day.date()} 04:00').tz_localize(self.timezone)
        opened, closed = self.at(day, 'open'), self.at(day, 'close')
        if at < four:
            phase, left, right = TradingPhase.OVERNIGHT, start, four
            if venue == 'nms' and day >= pd.Timestamp('2026-12-07'):
                nine = pd.Timestamp(f'{(day - pd.Timedelta(days=1)).date()} 21:00').tz_localize(self.timezone)
                if at < nine:
                    phase, right = TradingPhase.MAINTENANCE, nine
                else:
                    left = nine
            elif venue == 'nms':
                phase = TradingPhase.CLOSED
        elif at < opened:
            phase, left, right = TradingPhase.PRE_MARKET, four, opened
        elif at < closed:
            phase, left, right = TradingPhase.REGULAR, opened, closed
        else:
            phase, left, right = TradingPhase.POST_MARKET, closed, end
        for override_venue, override_start, override_end, override_phase in self.phase_overrides:
            if override_venue != venue:
                continue
            if override_start <= at < override_end:
                return PhaseWindow(override_phase, max(start, override_start), min(end, override_end), day)
            if left < override_end <= at:
                left = override_end
            if at < override_start < right:
                right = override_start
        return PhaseWindow(phase, left, right, day)

    def regular_session(self, at):
        at = instant(at)
        day = at.tz_convert(self.timezone).tz_localize(None).normalize()
        rows = self.sessions(day, day)
        return day if not rows.empty and rows.iloc[0].open <= at < rows.iloc[0].close else None

    def first_session(self, day, *, period: str = 'week'):
        day = session_date(day)
        self.sessions(day, day)
        if period == 'week':
            start = day - pd.Timedelta(days=day.weekday())
            end = start + pd.Timedelta(days=6)
        elif period == 'year':
            start, end = pd.Timestamp(day.year, 1, 1), pd.Timestamp(day.year, 12, 31)
        else:
            raise ValueError('period must be week or year')
        if start < self.coverage_start:
            raise ContractError('calendar coverage insufficient for period start')
        rows = self.sessions(start, min(end, self.coverage_end))
        if rows.empty:
            raise ContractError('no scheduled session in covered period')
        return rows.index[0]

    def next_session(self, at):
        """Return the next strictly future scheduled open and its aware times."""
        at = instant(at)
        day = at.tz_convert(self.timezone).tz_localize(None).normalize()
        self.sessions(day, day)
        future = self.schedule.loc[self.schedule.open > at]
        if future.empty:
            raise ContractError('calendar does not cover next session')
        row = future.iloc[0]
        return ScheduledSession(future.index[0], row.open, row.close)


@dataclass(frozen=True)
class ScheduledSession:
    session: pd.Timestamp
    open: pd.Timestamp
    close: pd.Timestamp


@dataclass(frozen=True)
class ClockDiagnostic:
    vendor_at: pd.Timestamp
    observed_at: pd.Timestamp
    offset: pd.Timedelta
    reasons: tuple[str, ...]


def diagnose_clock(clock: Mapping, calendar: AlpacaSessionCalendar, *, now: datetime,
                   tolerance=pd.Timedelta(seconds=5)) -> ClockDiagnostic:
    observed, vendor = instant(now), instant(clock['timestamp'])
    reasons = []
    if abs(vendor - observed) > pd.Timedelta(tolerance):
        reasons.append('clock_skew')
    if bool(clock['is_open']) != (calendar.regular_session(observed) is not None):
        reasons.append('session_state_mismatch')
    return ClockDiagnostic(vendor, observed, vendor - observed, tuple(reasons))
