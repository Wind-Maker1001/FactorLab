"""Replay frozen combined signals through public execution at independent capital levels."""
from __future__ import annotations

import argparse
from dataclasses import replace
from decimal import Decimal as D
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[2]
CAPITALS = (300000, 50000, 20000, 10000, 5000, 1000)
VARIANTS = ('expanded_equal', 'expanded_dynamic')


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def coverage(dates, source, execution, symbols):
    """Missing required raw observations terminate selection, never remove interior dates."""
    for day in dates:
        previous = source.benchmark.index[source.benchmark.index < day][-1]
        active = [s for s in symbols if source.bars[s].loc[:previous, 'close'].notna().any()]
        for session, field in ((previous, 'close'), (day, 'open'), (day, 'close')):
            observed = execution.prices(session, active, field)
            missing = set(active) - observed.keys()
            if missing:
                raise ValueError(f'missing raw {field} on {session}: {sorted(missing)}')


def metrics(daily, decisions, capital):
    nav = daily.nav
    peaks = nav.cummax().clip(lower=capital)
    target = float(decisions.target_notional.sum())
    orders = float(decisions.original_order_count.sum())
    return dict(sessions=len(daily), terminal_nav=float(nav.iloc[-1]),
                total_return=float(nav.iloc[-1] / capital - 1),
                maximum_drawdown=float((nav / peaks - 1).min()),
                target_notional=target, filled_notional=float(decisions.filled_notional.sum()),
                notional_realization=float(decisions.filled_notional.sum()) / target if target else None,
                valid_order_ratio=float(decisions.valid_order_count.sum()) / orders if orders else None,
                truncated_notional=float(decisions.truncated_notional.sum()),
                zero_fill_decisions=int((decisions.filled_notional == 0).sum()),
                mean_weight_deviation=float(daily.weight_deviation.mean()),
                **{field: float(daily[field].sum()) for field in ('fee', 'slippage', 'financing', 'borrow')})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--private-root', type=Path, required=True)
    parser.add_argument('--window', choices=('early', 'development', 'recent'), default='development')
    parser.add_argument('--sessions', type=int, default=70, help='0 runs the entire frozen window')
    parser.add_argument('--precision', nargs='+', choices=('integer', 'fractional-long'),
                        default=('integer', 'fractional-long'))
    parser.add_argument('--capitals', nargs='+', type=int, choices=CAPITALS, default=CAPITALS)
    parser.add_argument('--variants', nargs='+', choices=VARIANTS, default=VARIANTS)
    parser.add_argument('--features', action='store_true', help='Reuse frozen causal market kernels within this process')
    parser.add_argument('--reuse-inputs', action='store_true',
                        help='Reuse immutable full-history research observations')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.sessions < 0:
        parser.error('--sessions cannot be negative')
    for key in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
        os.environ[key] = '1'
    sys.path.insert(0, str(ROOT / 'src'))
    import pandas as pd
    from factorlab.strategies.portfolio_signal_runtime import PortfolioSignalStrategy
    from factorlab.trading.portfolio_risk import EquityMarginPolicy, PortfolioRiskLimits

    private = args.private_root
    frozen = private / 'p11-06/p11-07d-full-replacement-v1'
    driver = load_module('p17_continuous_driver', frozen / 'tooling/p11_06_continuous.py')
    from factorlab.research.capital_precision import PrecisionPortfolio, derived_metrics
    from itertools import product
    # Load only the existing envelope builder; never add the old runtime to sys.path.
    envelopes = load_module('p17_frozen_envelopes', frozen / 'runtime/src/factorlab/research/qlib_capital_capacity.py')
    binding = read_json(frozen / 'binding.json')
    protocol = read_json(frozen / 'protocol-fixed.json')
    market = private / 'p17-01/inputs/3/source/sector_iterations/data'
    source_root = private / 'p17-01/resource-source'
    sys.path.insert(0, str(source_root))
    from signal_entry import SleeveSignal
    benchmark = pd.read_parquet(market / 'benchmark.parquet').close
    execution = driver.ExecutionData.read(private / 'p11-06/execution-history-v2')
    # This is a ticker alias, not a change of economic instrument or price basis.
    for name in ('raw', 'adjusted'):
        frame = getattr(execution, name).reset_index()
        frame['symbol'] = frame.symbol.replace({'BRK.B': 'BRK-B'})
        setattr(execution, name, frame.set_index(['session', 'symbol']).sort_index())
    execution.actions = [dict(row, symbol='BRK-B' if row['symbol'] == 'BRK.B' else row['symbol'])
                         for row in execution.actions]
    assets = read_json(binding['asset_facts'])
    assets['assets'] = [dict(row, symbol='BRK-B' if row['symbol'] == 'BRK.B' else row['symbol'])
                        for row in assets['assets']]
    asset_rows = {row['symbol']: row for row in assets['assets']}
    args.output.mkdir(parents=True, exist_ok=False)
    summary = dict(status='DATA_LIMITED', window=args.window, accounts=[],
        price_basis='as_traded_reconstructed_from_latest_split_basis',
        corporate_actions='evidenced splits; ex-date gross dividend obligations; no guessed payment cash',
        cash_financing_qualification='unknown dividend payment dates change cash availability and financing; modeled rates and current asset flags',
        execution_model='public PortfolioExecutor/Store; next raw open plus slippage; full admitted fills; no historical depth claim',
        harness=str(frozen), public_source=str(ROOT / 'src'), source=str(source_root),
        advancement='Compare feasibility, order realization, tracking burden and economics; no acceptance threshold imposed')
    driver.write_json(args.output / 'summary.json', summary)

    class FullPrefixInputs(envelopes.FrozenSignalInputs):
        def event(self, **kwargs):
            if args.reuse_inputs:
                return self.session.event(**kwargs)
            limit = int((self.benchmark.index < kwargs['execution']).sum())
            return super().event(**kwargs, history_limit=limit)

    for variant in args.variants:
        package = private / 'p17-02/resource-packages' / (variant + '.zip')
        with zipfile.ZipFile(package) as archive:
            manifest = json.loads(archive.read('manifest.json'))
        configuration = manifest['configuration']['configuration']
        bars = {s: pd.read_parquet(market / (s + '.parquet')) for s in configuration['input_columns']}
        source = FullPrefixInputs(configuration, configuration, bars, benchmark, 'FROZEN_DELIVERY')
        if args.reuse_inputs:
            from factorlab.research.frozen_inputs import FrozenInputSession
            from factorlab.research.feature_cache import _digest
            from hashlib import sha256
            revision = sha256(''.join(_digest(bars[s]) for s in configuration['input_columns']).encode()
                + _digest(benchmark.to_frame()).encode()).hexdigest()
            source.session = FrozenInputSession(configuration, bars, benchmark, identity=dict(
                source=source.source, dataset_version=revision,
                action_version=sha256(json.dumps(execution.actions, sort_keys=True, default=str).encode()).hexdigest(),
                price_basis='yahoo_ratio', calendar='frozen-benchmark-sessions',
                timezone='America/New_York', open='09:30', close='16:00'))
        delivery_name = '05_combined_expanded_equal' if variant == 'expanded_equal' else '06_combined_expanded_dynamic'
        delivery = read_json(private / 'p17-01/inputs/0/FactorLab_Delivery_20261202' / delivery_name / 'config.json')
        bounds = delivery['calendar']['windows'][args.window]
        dates = benchmark.loc[bounds['start']:bounds['end']].index
        if args.sessions:
            dates = dates[:args.sessions]
        symbols = configuration['trade_symbols']
        coverage(dates, source, execution, symbols)
        rules = {}
        for symbol in symbols:
            row = asset_rows[symbol]
            rules[symbol] = dict(fractionable=bool(row['fractionable']), tradable=bool(row['tradable']),
                marginable=bool(row['marginable']), shortable=bool(row['shortable']),
                easy_to_borrow=bool(row['easy_to_borrow']),
                quantity_step=D('.000001') if row['fractionable'] else D(1), minimum_notional=D(1),
                time_in_force='DAY', maintenance_margin_requirement=max(
                    D(str(row.get('maintenance_margin_requirement', 30))), D(75) if symbol == 'TQQQ' else D(30)))
        costs = configuration['research_costs']['normal']
        annual_costs = dict(financing_annual=costs['finance'], stock_borrow_annual=costs['stock_borrow'],
                            qqq_borrow_annual=costs['qqq_borrow'])
        terms = {k: v if k in {'allow_short', 'initial_margin_basis'} else D(str(v))
                 for k, v in protocol['offline_candidate_margin'].items()}
        for capital, precision in product(args.capitals, args.precision):
            destination = args.output / f'{variant}-{capital}-{precision}'
            destination.mkdir()
            started = time.perf_counter()
            strategy = PortfolioSignalStrategy('offline-continuous', capital, configuration, 'signal_entry', 'SleeveSignal')
            from contextlib import ExitStack
            feature_context = ExitStack()
            signal_entry = SleeveSignal
            feature_scope = None
            if args.features:
                import return_rules
                import iterate_400
                from sector_iterations.common import TICKERS
                from factorlab.research.capital_features import capital_feature_entry
                cutoff = benchmark.index[benchmark.index < dates[-1]][-1]
                close = pd.DataFrame({symbol: bars[symbol]['close'] for symbol in TICKERS}).reindex(benchmark.index)
                signal_entry, feature_scope = feature_context.enter_context(capital_feature_entry(
                    close.loc[:cutoff], benchmark.loc[:cutoff], SleeveSignal, return_rules, iterate_400))
            strategy._signal = lambda: signal_entry
            owner = variant
            spec = strategy.describe()
            policy = EquityMarginPolicy(max_gross_exposure=None, max_initial_margin=None,
                                         max_maintenance_margin=None, **terms)
            limits = replace(PortfolioRiskLimits.from_config({}), equity_margin={owner: policy})
            portfolio = PrecisionPortfolio(destination, {owner: D(capital)}, {owner: spec},
                limits, policy, D(str(costs['fee'])), D(str(costs['slip'])), rules,
                'C' if precision == 'integer' else 'D',
                driver.market_time(dates[0], 9, 30), dynamic_budget=True, allocation_policy='original_order')
            try:
                daily, decisions = driver.run_continuous(portfolio=portfolio,
                    strategies={owner: strategy}, specs={owner: spec}, inputs={owner: source},
                    packages={owner: manifest['package_id']}, execution=execution, dates=dates,
                    costs=annual_costs, destination=destination, capital=capital)
                sleeves = pd.read_parquet(destination / 'sleeves.parquet')
                row = dict(variant=variant, capital=capital, precision=precision, start=str(dates[0].date()),
                    end=str(dates[-1].date()), wall_seconds=time.perf_counter() - started,
                    **metrics(daily, decisions, capital),
                    **derived_metrics(daily, decisions, capital, sleeves, execution))
                margin_marks = pd.DataFrame(portfolio.margin_marks).drop_duplicates('date', keep='last')
                margin_marks = margin_marks[pd.to_datetime(margin_marks.date).isin(daily.index)]
                margin_marks.to_parquet(destination / 'margin.parquet', index=False)
                for field in ('maintenance_margin_usd', 'maintenance_margin_nav'):
                    row['mean_' + field] = float(margin_marks[field].mean())
                    row['maximum_' + field] = float(margin_marks[field].max())
                rejected = D(0)
                requested = D(0)
                rejected_symbols = 0
                with (destination / 'receipts.jsonl').open(encoding='utf-8') as stream:
                    for line in stream:
                        receipt = json.loads(line)['receipt']
                        for symbol, detail in receipt['symbols'].items():
                            requested += abs(D(receipt['trade_target_notional'][symbol]))
                            rejected += abs(D(detail['rejected_notional']))
                            rejected_symbols += bool(detail['rejections'])
                row.update(unfilled_notional_fraction=float(rejected / requested) if requested else None,
                           rejected_symbol_decisions=rejected_symbols,
                           notional_realization_basis='filled-price notional / requested-open notional; slippage can exceed one')
                if feature_scope is not None:
                    driver.write_json(destination / 'feature-metrics.json', dict(
                        stats=dict(feature_scope.stats), retained_bytes=int(feature_scope.retained_bytes)))
                if args.reuse_inputs:
                    driver.write_json(destination / 'input-metrics.json', dict(
                        identity=source.session.identity, stats=dict(source.session.stats),
                        retained_bytes=source.session.retained_bytes))
                driver.write_json(destination / 'result.json', row)
                summary['accounts'].append(row)
                driver.write_json(args.output / 'summary.json', summary)
                print(json.dumps(row), flush=True)
            finally:
                portfolio.close()
                feature_context.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
