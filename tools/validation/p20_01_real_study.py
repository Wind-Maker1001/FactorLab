"""Bounded RAW-only standard-feature study using the existing WFO/account engines."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))

import numpy as np
import pandas as pd
import psutil

from factorlab.backtest import AShareExecutionBacktester, ExecutionBacktestConfig
from factorlab.backtest.fees import FeeSchedule
from factorlab.data.research_input import ResearchInputAdapter, SAFETY
from factorlab.dataset.identity import file_hash, frame_hash
from factorlab.factors.registry_v2 import FactorDefinition
from factorlab.factors.standard import catalog, compute
from factorlab.validation import ExpandingWalkForwardSplitter, WalkForwardRunner


def eligible_symbols(adapter, start, end):
    """Use only source-qualified uninterrupted intervals; never fill a price."""
    return [r['symbol'] for r in adapter.quality['securities']
            if any(i['start'] <= start and i['end'] >= end for i in r['intervals'])]


def feature_subset(preset, fields):
    return [d.name for d in catalog(preset) if set(d.input_fields) <= set(fields)]


def partition_compute(panel, names, *, preset, symbols_per_partition):
    parts = []
    symbols = sorted(panel.symbol.unique())
    for offset in range(0, len(symbols), symbols_per_partition):
        part = panel.loc[panel.symbol.isin(symbols[offset:offset + symbols_per_partition])]
        parts.append(compute(part, names, preset=preset))
    return pd.concat(parts).reindex(panel.index)


def reconcile(executed, initial_cash):
    nav = executed.nav.set_index('date')
    market = executed.positions.groupby('date').market_value.sum().reindex(nav.index, fill_value=0)
    errors = dict(nav_cash_positions=float((nav.cash + market - nav.portfolio_value).abs().max()),
                  cash_flows=float((initial_cash + (nav.sell_notional - nav.buy_notional
                      - nav.transaction_cost).cumsum() - nav.cash).abs().max()),
                  normalized_nav=float((nav.strategy_nav - nav.portfolio_value / initial_cash).abs().max()))
    np.testing.assert_allclose(nav.cash + market, nav.portfolio_value, rtol=1e-12, atol=1e-7)
    np.testing.assert_allclose(initial_cash + (nav.sell_notional - nav.buy_notional
        - nav.transaction_cost).cumsum(), nav.cash, rtol=1e-12, atol=1e-7)
    np.testing.assert_allclose(nav.strategy_nav, nav.portfolio_value / initial_cash, rtol=1e-12)
    assert (nav.cash >= -1e-7).all()
    assert (executed.positions.shares % 100 == 0).all()
    assert (executed.signals.execution_date > executed.signals.date).all()
    return errors


def run(args):
    started = time.perf_counter()
    process = psutil.Process()
    rss = [process.memory_info().rss]
    adapter = ResearchInputAdapter(args.candidate, args.source,
                                  file_hash(args.candidate / 'manifest.json'))
    start, end = '2015-01-05', '2018-12-28'
    symbols = eligible_symbols(adapter, start, end)
    bars = adapter.bars.loc[adapter.bars.symbol.isin(symbols)].copy()
    bars['date'] = pd.to_datetime(bars.date)
    bars = bars.sort_values(['symbol', 'date']).reset_index(drop=True)
    panel = bars.rename(columns={f'raw_{f}': f for f in ('open', 'high', 'low', 'close')})
    fields = ['open', 'high', 'low', 'close', 'volume']
    args.output.mkdir(parents=True, exist_ok=False)
    coverage, performance = {}, []
    selected = None
    for preset in ('Alpha158', 'Alpha360'):
        names = feature_subset(preset, fields)
        coverage[preset] = dict(total=len(catalog(preset)), calculable=len(names),
            fraction=len(names) / len(catalog(preset)), names=names,
            excluded=[d.name for d in catalog(preset) if d.name not in names],
            inputs=fields, price_basis='RAW; no VWAP or adjusted inputs synthesized')
        reference_features = None
        for size in (2, 8):
            clock = time.perf_counter()
            features = partition_compute(panel, names, preset=preset, symbols_per_partition=size)
            if reference_features is None:
                reference_features = features
            else:
                pd.testing.assert_frame_equal(features, reference_features, check_exact=True)
            rss.append(process.memory_info().rss)
            performance.append(dict(preset=preset, symbols_per_partition=size,
                partitions=int(np.ceil(len(symbols) / size)), rows=len(panel), columns=len(names),
                elapsed_seconds=time.perf_counter() - clock, rss_bytes=rss[-1],
                feature_bytes=int(features.memory_usage(index=True, deep=True).sum()),
                finite_values=int(np.isfinite(features.to_numpy()).sum())))
            if preset == 'Alpha360' and size == 8:
                selected = features
    names = coverage['Alpha360']['names']
    dataset = pd.concat([bars[['date', 'symbol']], selected], axis=1)
    grouped = bars.groupby('symbol', sort=False)
    dataset['entry_date'] = grouped.date.shift(-1)
    dataset['exit_date'] = grouped.date.shift(-6)
    dataset['RAW_RET5'] = grouped.raw_open.shift(-6) / grouped.raw_open.shift(-1) - 1
    # Full 59-observation warmup, then a fixed 2016--2018 research interval.
    ready = grouped.cumcount().ge(59) & dataset.date.ge('2016-01-01')
    dataset = dataset.loc[ready & dataset.exit_date.notna()].replace([np.inf, -np.inf], np.nan)
    dataset = dataset.sort_values(['date', 'symbol']).reset_index(drop=True)
    calendar = pd.DatetimeIndex(sorted(bars.date.unique()))
    research_calendar = calendar[(calendar >= '2016-01-01') & (calendar <= dataset.date.max())]
    runner = WalkForwardRunner(ExpandingWalkForwardSplitter(initial_train_months=12,
        validation_months=3, test_months=3, step_months=3, purge_days=5, embargo_days=5),
        model_name='ridge', feature_names=names, target_col='RAW_RET5',
        ridge_alphas=(1.0,), top_k=3, minimum_cross_section=5)
    clock = time.perf_counter()
    walk = runner.run(dataset, calendar=research_calendar)
    wfo_seconds = time.perf_counter() - clock
    first, last = walk.predictions.date.min(), walk.predictions.date.max()
    execution_dates = calendar[(calendar >= first) & (calendar <= calendar[calendar.get_loc(last) + 1])]
    execution_bars = bars.loc[bars.date.isin(execution_dates)]
    reference_symbol = symbols[0]
    benchmark = execution_bars.loc[execution_bars.symbol.eq(reference_symbol),
                                   ['date', 'raw_open', 'raw_close']]
    configuration = ExecutionBacktestConfig(top_k=3, minimum_cross_section=5,
        benchmark_open_price_column='raw_open', benchmark_close_price_column='raw_close')
    fees = FeeSchedule.a_share_default()
    clock = time.perf_counter()
    executed = AShareExecutionBacktester(configuration, fee_schedule=fees).run(
        walk.predictions, execution_bars, benchmark)
    execution_seconds = time.perf_counter() - clock
    errors = reconcile(executed, configuration.initial_cash)
    for name, frame in dict(predictions=walk.predictions, folds=walk.fold_summary,
            fit_audit=walk.diagnostic_audit, nav=executed.nav, trades=executed.trades,
            positions=executed.positions, rejections=executed.rejections,
            signals=executed.signals, target_comparison=executed.target_comparison).items():
        frame.to_parquet(args.output / f'{name}.parquet', index=False)
    rss.append(process.memory_info().rss)
    report = dict(source_kind='REAL_CANDIDATE', safety=SAFETY,
        source_manifest=adapter.manifest, candidate=str(args.candidate), source=str(args.source),
        calendar_kind='OBSERVED_SECURITY_SESSIONS_ONLY', symbols=symbols,
        selection='All symbols qualified by existing contiguous intervals over 2015-01-05--2018-12-28',
        price_basis='RAW_ONLY; no corporate-action/total-return adjustment; no historical PIT admission',
        status='Vendor trade_status/is_st mapping retained; historical certification unknown',
        benchmark=f'{reference_symbol} raw security reference; NOT a market benchmark',
        coverage=coverage, performance=performance, observations=len(panel),
        dataset_rows=len(dataset), complete_feature_rows=int(dataset[names].notna().all(axis=1).sum()),
        label='RAW_RET5: next observed open to sixth observed open; no excess-return claim',
        partition_policy='Whole-symbol history partitions; bounded feature compute only; existing dense WFO',
        folds=len(walk.fold_summary), predictions=len(walk.predictions),
        wfo_seconds=wfo_seconds, execution_seconds=execution_seconds,
        execution_config=asdict(configuration), fee_schedule=[asdict(rule) for rule in fees.rules],
        factors=[asdict(FactorDefinition.standard('Alpha360', name, factor_id=name).ref) for name in names],
        dataset_content_hash=frame_hash(dataset),
        ledger_rows=dict(nav=len(executed.nav), trades=len(executed.trades), positions=len(executed.positions),
                         rejections=len(executed.rejections)), reconciliation_max_absolute_error=errors,
        final_strategy_nav=float(executed.nav.strategy_nav.iloc[-1]),
        peak_working_set_bytes=process.memory_info().peak_wset,
        rss_stage_max_bytes=max(rss),
        rss_measurement='Windows process-lifetime peak working set; single process, threaded BLAS',
        elapsed_seconds=time.perf_counter() - started)
    (args.output / 'study.json').write_text(json.dumps(report, indent=2, default=str), encoding='utf-8')
    print(json.dumps({k: report[k] for k in ('symbols', 'observations', 'dataset_rows', 'folds',
        'predictions', 'ledger_rows', 'reconciliation_max_absolute_error', 'final_strategy_nav',
        'rss_stage_max_bytes', 'elapsed_seconds')}, indent=2))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', type=Path, default=Path('E:/FactorLabData/candidates/p6-d01-multisecurity-20261110-release'))
    parser.add_argument('--source', type=Path, default=Path('E:/FactorLabData/candidates/p5-r03-real-pairs-20261110-v2'))
    parser.add_argument('--output', type=Path, required=True)
    run(parser.parse_args())


if __name__ == '__main__':
    main()
