"""Qualified raw-price feature/label panels and execution adapters."""
from factorlab.data.hub.price_consumption import execution_bars, require_fields
import numpy as np
import pandas as pd

from factorlab.factors.expression_contracts import FIELDS, Node
from factorlab.factors.expression_engine import compile_expression
from factorlab.factors.registry_v2 import FactorDefinition, FactorRegistrySnapshot, FactorDataContext

KEYS = ['date', 'symbol']
PRICES = ['raw_open', 'raw_high', 'raw_low', 'raw_close']
TARGET = 'RAW_FWD_OPEN5'


def build_raw_panel(result, members, calendar, config, *, identity):
    """Gate every raw label/factor input before the existing study builds labels.

    The study remains retrospective and its existing status/missing-path filters
    still apply. A qualified price alone cannot establish PIT or tradability.
    """
    requirements = {field: ("RAW_LABEL", "CNY/share") for field in PRICES}
    require_fields(result, requirements, identity=identity)
    require_fields(result, {field: ("RAW_FACTOR", "CNY/share") for field in PRICES}, identity=identity)
    frame = require_fields(result, {"volume": ("UNIT_FACTOR", "shares")}, identity=identity)
    data, profile, snapshot, refs = build_panel(frame, members, calendar, config)
    data.attrs["price_consumption"] = {"source_id": identity[0], "data_version": identity[1],
                                       "purpose": "RAW_LABEL_AND_FACTOR", "pit": "UNVERIFIED"}
    return data, profile, snapshot, refs


def run_execution(engine, scores, result, benchmark, *, identity, **kwargs):
    """Gate stock marks before invoking the unchanged execution engine.

    Benchmark inputs retain the engine's separate benchmark contract. Independent
    Valuation objects remain book-accounting inputs, not market price columns.
    """
    bars = execution_bars(result, identity=identity, config=engine.config, **kwargs)
    output = engine.run(scores, bars, benchmark)
    output.nav.attrs["price_consumption"] = bars.attrs["price_consumption"]
    return output


def raw_registry():
    close = Node('Field', value='raw_close')
    volume = Node('Field', value='volume')
    def ratio(left, right):
        return Node('SafeDiv', (left, right))
    def mean(node, window):
        return Node('RollingMean', (node,), param=window)
    expressions = {
        **{f'RAW_MOM{w}': Node('Sub', (ratio(close, Node('Lag', (close,), param=w)), Node('Const', value=1.0))) for w in (5, 20, 60)},
        'RAW_TREND20': Node('Sub', (ratio(close, mean(close, 20)), Node('Const', value=1.0))),
        'RAW_VOL20': Node('RollingStd', (Node('Sub', (ratio(close, Node('Lag', (close,), param=1)), Node('Const', value=1.0))),), param=20),
        'RAW_RANGE20': mean(ratio(Node('Sub', (Node('Field', value='raw_high'), Node('Field', value='raw_low'))), close), 20),
        'RAW_VOLUME5_20': ratio(mean(volume, 5), mean(volume, 20)),
    }
    definitions = tuple(FactorDefinition.from_expression(name, 'raw-exploratory-v1', compile_expression(node)) for name, node in expressions.items())
    snapshot = FactorRegistrySnapshot(definitions)
    return snapshot, tuple(d.ref for d in definitions)


def require_raw(config):
    if config['price_basis'] != 'RAW_PRICE_EXPLORATORY':
        raise ValueError('HFQ_UNVERIFIED: only explicitly named RAW_PRICE_EXPLORATORY is permitted')


def build_panel(bars, members, calendar, config):
    """Normalize on signal-known eligibility, never future-label availability."""
    require_raw(config)
    dates = pd.DatetimeIndex(calendar)
    if dates.has_duplicates or not dates.is_monotonic_increasing:
        raise ValueError('calendar must be unique and increasing')
    if bars.duplicated(KEYS).any() or members.duplicated(KEYS).any():
        raise ValueError('duplicate security-date identity')
    symbols = sorted(bars.symbol.unique())
    grid = pd.MultiIndex.from_product([symbols, dates], names=['symbol', 'date'])
    panel = bars.set_index(['symbol', 'date']).reindex(grid).reset_index()
    values = panel[PRICES + ['volume']].to_numpy(dtype=float)
    ready = (np.isfinite(values).all(axis=1) & panel[PRICES].gt(0).all(axis=1)
             & panel.volume.gt(0) & panel.suspended.eq(0) & panel.st_status.eq(0)
             & panel.raw_low.le(panel[['raw_open', 'raw_close']].min(axis=1))
             & panel.raw_high.ge(panel[['raw_open', 'raw_close']].max(axis=1))
             & panel.raw_low.le(panel.raw_high))
    missing_keys = int(panel.raw_open.isna().sum())
    invalid_ohlc = int((panel.raw_low.gt(panel[['raw_open', 'raw_close']].min(axis=1)) | panel.raw_high.lt(panel[['raw_open', 'raw_close']].max(axis=1))).sum())
    panel.loc[~ready, PRICES + ['volume']] = np.nan
    # Interpreter requires its full whitelist; unavailable, unused fields stay NaN.
    for name in FIELDS:
        if name != 'RET1' and name not in panel:
            panel[name] = np.nan
    snapshot, refs = raw_registry()
    features = snapshot.compute(panel, refs, calendar=dates, context=FactorDataContext(data_source='REAL_CANDIDATE_BIGQUANT_RAW'))
    names = [ref.factor_id for ref in refs]
    history_ready = ready.groupby(panel.symbol, sort=False).transform(lambda v: v.rolling(61, min_periods=61).sum().eq(61))
    eligible = members.merge(panel[KEYS].assign(signal_ready=history_ready.to_numpy()), on=KEYS, how='left', validate='one_to_one')
    eligible = eligible.merge(features, on=KEYS, how='left', validate='one_to_one')
    signal = eligible.signal_ready.eq(True) & eligible[names].notna().all(axis=1)
    scaled = eligible.loc[signal, KEYS + names].copy()
    grouped = scaled.groupby('date')[names]
    mu, sigma = grouped.transform('mean'), grouped.transform(lambda v: v.std(ddof=0))
    scaled[names] = (scaled[names] - mu) / sigma.replace(0, np.nan)
    # Endpoints t+1 and t+6 are five open-to-open intervals. Every intervening
    # observed session must have valid raw fields and non-suspended status.
    grouped_panel = panel.groupby('symbol', sort=False)
    entry = grouped_panel.raw_open.shift(-1)
    exit_price = grouped_panel.raw_open.shift(-6)
    path = pd.Series(ready.to_numpy(), index=panel.index)
    valid_path = path.copy()
    for offset in range(1, 7):
        valid_path &= path.groupby(panel.symbol, sort=False).shift(-offset).eq(True)
    labels = panel[KEYS].copy()
    labels[TARGET] = (exit_price / entry - 1).where(valid_path)
    jump = grouped_panel.raw_close.pct_change(fill_method=None).abs().gt(0.2)
    jump_path = jump.copy()
    for offset in range(1, 7):
        jump_path |= jump.groupby(panel.symbol, sort=False).shift(-offset).eq(True)
    labels['possible_action_jump_path'] = jump_path
    position = dates.get_indexer(panel.date)
    for name, offset in [('entry_date', 1), ('exit_date', 6)]:
        labels[name] = pd.to_datetime([dates[p + offset] if p + offset < len(dates) else pd.NaT for p in position])
    combined = scaled.merge(labels, on=KEYS, validate='one_to_one')
    complete = combined[names + [TARGET]].notna().all(axis=1)
    data = combined.loc[complete].sort_values(KEYS).reset_index(drop=True)
    counts = data.groupby('date').symbol.transform('size')
    data = data.loc[counts.ge(config['minimum_cross_section'])].reset_index(drop=True)
    profile = dict(member_days=len(members), signal_feature_ready=int(signal.sum()),
        complete_feature_label_rows=int(complete.sum()), common_rows=len(data), common_dates=int(data.date.nunique()),
        missing_raw_open_grid_rows=missing_keys, rejected_grid_rows=int((~ready).sum()),
        common_possible_action_jump_paths=int(data.possible_action_jump_path.sum()),
        suspended_source_rows=int(panel.suspended.eq(1).sum()),
        unknown_status_grid_rows=int((~panel.suspended.isin([0, 1]) | panel.st_status.isna()).sum()),
        nonfinite_ohlcv_grid_rows=int((~np.isfinite(values).all(axis=1)).sum()),
        invalid_ohlc_source_rows=invalid_ohlc,
        feature_missing_rate={n: float(eligible[n].isna().mean()) for n in names},
        feature_coverage=float(signal.mean()), label_evaluable_given_features=float(complete.mean()),
        label_evaluable_member_rate=float(eligible[KEYS].merge(labels, on=KEYS, how='left')[TARGET].notna().mean()))
    return data, profile, snapshot, refs
