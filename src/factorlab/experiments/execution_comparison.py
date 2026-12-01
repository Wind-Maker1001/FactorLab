"""Causal, interval-aligned research/execution evidence for ExperimentTracker.

Sources declare identity, coverage window and nonoverlapping [start, end) rows.
Returns are decimal period returns; fee/slippage are positive currency costs,
funding is signed currency cash flow. Slippage is attribution, not an extra
subtraction from ledger NAV. Unknown observations propagate to null.
"""
import csv
from datetime import datetime, timedelta, timezone
import math
from pathlib import Path

IDENTITY_FIELDS = ('strategy_id', 'config_hash', 'package_hash', 'currency')
RETURN_FIELDS = ('signal_return', 'target_return', 'actual_gross_return', 'actual_net_return')
CASH_FIELDS = ('fees', 'slippage', 'funding')
MEAN_FIELDS = ('position_deviation', 'data_latency_ms', 'execution_latency_ms')


def _time(value):
    result = datetime.fromisoformat(value) if isinstance(value, str) else value
    if result.tzinfo is None:
        raise ValueError('Comparison timestamps require timezone')
    return result.astimezone(timezone.utc)


def _window(value):
    start, end = map(_time, value)
    if start >= end:
        raise ValueError('Window must have positive duration')
    return start, end


def _number(value):
    if value is None or value == '':
        return None
    if isinstance(value, bool):
        raise ValueError('Boolean is not a numeric observation')
    result = float(value)
    if not math.isfinite(result):
        raise ValueError('Observations must be finite or null')
    return result


def _rows(source):
    coverage = _window(source['window'])
    rows = []
    previous = coverage[0]
    for row in source['rows']:
        start, end = _window((row['start'], row['end']))
        if start < previous or start < coverage[0] or end > coverage[1]:
            raise ValueError('Rows must be ordered, nonoverlapping and within coverage')
        for field in RETURN_FIELDS + CASH_FIELDS + MEAN_FIELDS + ('risk_triggers',):
            value = _number(row.get(field))
            if field in ('fees', 'slippage', 'data_latency_ms', 'execution_latency_ms', 'risk_triggers') and value is not None and value < 0:
                raise ValueError(f'{field} must be nonnegative')
            if field in RETURN_FIELDS and value is not None and value < -1:
                raise ValueError('Period return cannot be below -1')
        rows.append((start, end, row))
        previous = end
    return rows


def compare_execution(*, identity, window, research, execution, artifacts=None):
    """Return append_run keyword groups without changing Tracker compare rules.

    Research rows supply signal_return/target_return; execution rows supply
    actual_gross_return/actual_net_return, cash fields, mean diagnostics and
    risk_triggers. Position deviation is caller-computed absolute position
    difference in the declared currency. Latencies are per-interval means.
    All intervals must tile the common coverage exactly on both sides.
    """
    if any(not isinstance(identity.get(k), str) or not identity[k].strip() for k in IDENTITY_FIELDS):
        raise ValueError('Explicit strategy/config/package/currency identity required')
    for source in (research, execution):
        if source['identity'] != identity:
            raise ValueError('Source identity conflict')
    requested = _window(window)
    windows = [requested, _window(research['window']), _window(execution['window'])]
    start, end = max(w[0] for w in windows), min(w[1] for w in windows)
    if start >= end:
        raise ValueError('No common window')
    selected = []
    for source in (research, execution):
        rows = [(a, b, r) for a, b, r in _rows(source) if a < end and b > start]
        cursor = start
        for a, b, _ in rows:
            if a != cursor or b > end:
                raise ValueError('Common window must be tiled by complete intervals')
            cursor = b
        if cursor != end:
            raise ValueError('Incomplete common window')
        selected.append(rows)
    if [(a, b) for a, b, _ in selected[0]] != [(a, b) for a, b, _ in selected[1]]:
        raise ValueError('Research and execution intervals must align')
    metrics = {}
    for fields, rows in ((RETURN_FIELDS[:2], selected[0]), (RETURN_FIELDS[2:] + CASH_FIELDS + MEAN_FIELDS + ('risk_triggers',), selected[1])):
        for field in fields:
            values = [_number(r.get(field)) for _, _, r in rows]
            if any(v is None for v in values):
                metrics[field] = None
            elif field in RETURN_FIELDS:
                metrics[field] = math.prod(1 + v for v in values) - 1
            elif field in MEAN_FIELDS:
                durations = [(b - a).total_seconds() for a, b, _ in rows]
                metrics[field] = sum(v * d for v, d in zip(values, durations)) / sum(durations)
            else:
                metrics[field] = sum(values)
    for name, left, right in (
        ('target_minus_signal_return', 'target_return', 'signal_return'),
        ('actual_gross_minus_target_return', 'actual_gross_return', 'target_return'),
    ):
        metrics[name] = None if metrics[left] is None or metrics[right] is None else metrics[left] - metrics[right]
    return dict(portfolio_metrics=metrics, validation={
        'execution_comparison': {'schema': 'FACTORLAB_EXECUTION_COMPARISON_V1',
            'identity': dict(identity), 'requested_window': [t.isoformat() for t in requested],
            'common_window': [start.isoformat(), end.isoformat()], 'intervals': len(selected[0]),
            'return_unit': 'decimal_compounded', 'cash_unit': identity['currency'],
            'position_deviation_unit': identity['currency'],
            'cash_signs': 'fees/slippage positive cost; funding positive receipt',
            'missing': 'null; any missing interval propagates',
            'latency_aggregation': 'duration-weighted interval means',
            'slippage': 'attribution already embedded in fills; do not subtract again'}},
        artifacts=artifacts or {})


def daily_csv_source(path, *, identity, window, role, period_seconds=None, initial_equity=None,
                     return_column=None, time_column='date', timestamp_position='start', fee_column='fee'):
    """Adapt existing daily.csv exports with explicit clock semantics.

    The selected time column labels interval start or end as explicitly declared.
    With return_column that column is a period return. Otherwise equity is
    end-of-interval NAV and initial_equity precedes the first exported row.
    Account-replay exports use time_column='timestamp' and fee_column='fees'.
    period_seconds is mandatory (hourly exports are not necessarily daily).
    Ledger equity returns are net, never relabelled as gross. Missing fee,
    slippage, funding and diagnostics remain null. No zero-funding assumption.
    """
    if role not in ('signal', 'target', 'execution'):
        raise ValueError('role must be signal, target or execution')
    if period_seconds is None or period_seconds <= 0:
        raise ValueError('Explicit positive period_seconds required')
    if return_column is None and role != 'execution':
        raise ValueError('Research CSV requires an explicit return column')
    if timestamp_position not in ('start', 'end'):
        raise ValueError('timestamp_position must be start or end')
    previous = _number(initial_equity)
    previous_end = None
    rows = []
    with Path(path).open(newline='', encoding='utf-8-sig') as stream:
        for raw in csv.DictReader(stream):
            start = _time(raw[time_column])
            if timestamp_position == 'end':
                start -= timedelta(seconds=period_seconds)
            row = dict(start=start.isoformat(), end=(start + timedelta(seconds=period_seconds)).isoformat())
            if return_column is not None:
                value = _number(raw[return_column])
            else:
                equity = _number(raw['equity'])
                if previous == 0:
                    raise ValueError('Cannot calculate return from zero equity')
                value = (None if previous is None or equity is None
                         or (previous_end is not None and start != previous_end)
                         else equity / previous - 1)
                previous = equity
                previous_end = start + timedelta(seconds=period_seconds)
            row[{'signal': 'signal_return', 'target': 'target_return', 'execution': 'actual_net_return'}[role]] = value
            if role == 'execution':
                for target, column in (('fees', fee_column), ('slippage', 'slippage'), ('funding', 'funding')):
                    row[target] = _number(raw.get(column))
                for field in MEAN_FIELDS + ('risk_triggers', 'actual_gross_return'):
                    row[field] = _number(raw.get(field))
            rows.append(row)
    source = dict(identity=dict(identity), window=window, rows=rows)
    _rows(source)
    return source
