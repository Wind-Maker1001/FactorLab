"""Frozen BH lifecycle supplement and deterministic original BH diagnostics."""
import argparse
import json
from pathlib import Path
import pandas as pd
from factorlab.experiments.grid_exposure_benchmark import fifo_control
from factorlab.research.multi_mechanism import load_panel
from factorlab.research.multi_mechanism_execution import replay
from factorlab.research.supplement_metrics import execution_metrics


def run(definition_path, data_path, output, diagnostic=False):
    definition = json.loads(Path(definition_path).read_text())
    frozen = definition.get('bh_lifecycle')
    if frozen is None:
        raise ValueError('definition must embed frozen bh_lifecycle configuration')
    bars, funding = load_panel(data_path, definition)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    if (output/"report.json").exists() or (output/"frozen-definition.json").exists():
        raise FileExistsError("study output already contains a run")
    (output / 'frozen-definition.json').write_text(json.dumps({'lifecycle': frozen, 'source': definition}, indent=2))
    daily_rows, audits, failures, metric_rows = [], [], [], []
    for fold in definition['folds']:
        start, end = map(pd.Timestamp, fold['test'])
        funding_end = end-pd.Timedelta(hours=1) if diagnostic else end
        window_funding = {symbol:frame.loc[frame.timestamp.ge(start) & frame.timestamp.le(funding_end)] for symbol,frame in funding.items()}
        for case in definition['cost_cases']:
            for benchmark in (['original-BH'] if diagnostic else ['BH-A', 'BH-B']):
                root = output / fold['id'] / case['id'] / benchmark
                root.mkdir(parents=True)
                snapshots = []
                weights = pd.DataFrame((.8 if benchmark == 'BH-B' else 1.) / len(bars),
                    index=[start-pd.Timedelta(hours=1)], columns=sorted(bars))
                costs = definition['execution']
                try:
                    result = replay(bars, weights, funding, definition['rules'], start,
                        end-pd.Timedelta(hours=1), capital=definition['initial_capital_usdt'],
                        fee_rate=costs['fee_rate']*case['fee_multiplier'],
                        slippage_bps=costs['slippage_bps']*case['slippage_multiplier'],
                        participation=costs['participation']*case['capacity_multiplier'],
                        fill_ratio=case['fill_ratio'], delay_bars=case['delay_bars'],
                        lifecycle=None if diagnostic else benchmark, observer=snapshots.append)
                except (ValueError, ArithmeticError) as exc:
                    pd.DataFrame(snapshots).to_csv(root/'snapshots.csv', index=False)
                    failures.append(dict(fold=fold['id'], case=case['id'], benchmark=benchmark, error=repr(exc)))
                    if not diagnostic:
                        raise
                    continue
                result['hourly'] = pd.DataFrame(snapshots).set_index('timestamp')
                investable = bool(result['daily']['return'].notna().all())
                measured = execution_metrics(result, bars, definition['initial_capital_usdt'],
                    include_returns=investable)
                metric_rows.append(dict(benchmark=benchmark, case=case['id'], fold=fold['id'],
                    investable_full_calendar=investable,
                    terminal_equity=float(result['daily'].equity.iloc[-1]),
                    termination=result['terminal']['termination'],
                    default_timestamp=result['terminal']['default_timestamp'],
                    trigger_count=sum(row['phase'] == 'trigger' for row in snapshots), **measured))
                result['daily'].to_csv(root/'daily.csv')
                result['fills'].to_csv(root/'fills.csv', index=False)
                pd.DataFrame(snapshots).to_csv(root/'snapshots.csv', index=False)
                (root/'terminal.json').write_text(json.dumps(result['terminal'], default=str, indent=2))
                for date, row in result['daily'].iterrows():
                    daily_rows.append(dict(benchmark=benchmark, case=case['id'], fold=fold['id'],
                        date=date.normalize(), strategy_return=row['return'],
                        valuation_return=row.get('valuation_return',row['return']),
                        investable_return=row.get('investable_return',True),
                        valuation_only=row.get('valuation_only',False), equity=row['equity']))
                total, independent_funding, realized, independent_fees = 0., 0., 0., 0.
                for symbol, frame in bars.items():
                    fills = result['fills']
                    group = fills[fills.symbol.eq(symbol)].rename(columns={'quantity':'executed_shares', 'price':'execution_price'})
                    mark = float(frame.loc[frame.index < end].close.iloc[-1])
                    fifo = fifo_control(group, mark)
                    total += fifo['sold_fifo_net'] + fifo['residual_net']
                    independent_fees += group.fee.sum()
                    inventory, basis = 0., 0.
                    for fill in group.itertuples():
                        if fill.side == 'BUY':
                            basis = (basis*inventory+fill.executed_shares*fill.execution_price)/(inventory+fill.executed_shares)
                            inventory += fill.executed_shares
                        else:
                            realized += fill.executed_shares*(fill.execution_price-basis)
                            inventory -= fill.executed_shares
                    for event in window_funding[symbol].itertuples():
                        if start <= event.timestamp <= end:
                            prior = group[group.timestamp < event.timestamp]
                            held = prior.executed_shares.where(prior.side.eq('BUY'), -prior.executed_shares).sum()
                            independent_funding -= held*event.mark*event.rate
                expected_nav = definition['initial_capital_usdt'] + total + independent_funding
                expected_cash = definition['initial_capital_usdt'] + realized-independent_fees+independent_funding
                terminal = result['terminal']
                record = dict(benchmark=benchmark, case=case['id'], fold=fold['id'],
                    fifo_nav=expected_nav, actual_nav=terminal['equity'],
                    reconstructed_cash=expected_cash, actual_cash=terminal['cash'],
                    funding=independent_funding, actual_funding=terminal['funding'])
                record['passed'] = all(abs(a-b) <= 1e-6 for a,b in [(expected_nav,terminal['equity']),
                    (expected_cash,terminal['cash']), (independent_funding,terminal['funding'])])
                daily_audits = []
                for timestamp, daily_row in result['daily'].iterrows():
                    boundary = timestamp + pd.Timedelta(hours=1)
                    final = boundary == end
                    day_pnl, day_funding, day_realized, day_fees = 0., 0., 0., 0.
                    for symbol, frame in bars.items():
                        fills = result['fills']
                        before = fills.timestamp.le(boundary) if final else fills.timestamp.lt(boundary)
                        group = fills[before & fills.symbol.eq(symbol)].rename(columns={'quantity':'executed_shares','price':'execution_price'})
                        fifo = fifo_control(group, float(frame.loc[timestamp, 'close']))
                        day_pnl += fifo['sold_fifo_net'] + fifo['residual_net']
                        day_fees += group.fee.sum()
                        inventory, basis = 0., 0.
                        for fill in group.itertuples():
                            if fill.side == 'BUY':
                                basis = (basis*inventory+fill.executed_shares*fill.execution_price)/(inventory+fill.executed_shares)
                                inventory += fill.executed_shares
                            else:
                                day_realized += fill.executed_shares*(fill.execution_price-basis)
                                inventory -= fill.executed_shares
                        for event in window_funding[symbol].itertuples():
                            if event.timestamp < start or (event.timestamp > boundary if final else event.timestamp >= boundary):
                                continue
                            prior = group[group.timestamp < event.timestamp]
                            held = prior.executed_shares.where(prior.side.eq('BUY'),-prior.executed_shares).sum()
                            day_funding -= held*event.mark*event.rate
                    nav = definition['initial_capital_usdt']+day_pnl+day_funding
                    cash = definition['initial_capital_usdt']+day_realized-day_fees+day_funding
                    passed = abs(nav-daily_row.equity)<=1e-6 and abs(cash-daily_row.cash)<=1e-6 and abs(day_funding-daily_row.funding)<=1e-6
                    daily_audits.append(dict(timestamp=str(timestamp), fifo_nav=nav, actual_nav=daily_row.equity,
                        reconstructed_cash=cash, actual_cash=daily_row.cash, funding=day_funding,
                        actual_funding=daily_row.funding, passed=bool(passed)))
                (root/'independent-daily-audit.json').write_text(json.dumps(daily_audits, indent=2))
                record['daily_audit_passed'] = all(row['passed'] for row in daily_audits)
                record['passed'] = record['passed'] and record['daily_audit_passed']
                audits.append(record)
                if not record['passed']:
                    raise ValueError(f'independent lifecycle audit failed: {record}')
    pd.DataFrame(metric_rows).to_csv(output/'metrics.csv', index=False)
    pd.DataFrame(daily_rows).to_csv(output/'daily-returns.csv', index=False)
    (output/'audits.json').write_text(json.dumps(audits, indent=2))
    (output/'failures.json').write_text(json.dumps(failures, indent=2))
    return dict(cells=len(audits), failures=len(failures), days=len(daily_rows))


def run_study(definition_path, data_path, output, commit):
    result = run(definition_path, data_path, output)
    (Path(output)/'provenance.json').write_text(json.dumps({'commit':commit}, indent=2))
    report = dict(result, source_commit=commit)
    (Path(output)/'report.json').write_text(json.dumps(report, indent=2))
    return report


