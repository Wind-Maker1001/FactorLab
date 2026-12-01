"""Paired historical comparison of frozen rank policies and supplemental BH books."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
import numpy as np
import pandas as pd

from factorlab.research.automatic import write_json
from factorlab.research.champion import SelectionPolicy, objective, paired_evidence


def return_metrics(returns):
    r = np.asarray(returns, dtype=float)
    wealth = np.r_[1., np.cumprod(1+r)]
    vol = r.std(ddof=1)*np.sqrt(365)
    dd = float((1-wealth/np.maximum.accumulate(wealth)).max())
    return dict(days=len(r), net_return=float(wealth[-1]-1),
                annual_mean_net_return=float(r.mean()*365),
                annual_volatility=float(vol), max_drawdown=dd,
                sharpe=float(r.mean()*365/vol) if vol else None)


def compare(original, supplement, output, contract):
    frozen = json.loads(Path(contract).read_text())
    original, supplement, output = map(Path, (original, supplement, output))
    output.mkdir(parents=True, exist_ok=False)
    locks = json.loads((original/'folds.json').read_text())
    benchmark = pd.read_csv(supplement/'daily-returns.csv')
    benchmark['date'] = pd.to_datetime(benchmark.date, utc=True).dt.normalize().dt.tz_localize(None)
    books, valuation_only = {}, {}
    for (name, case), rows in benchmark.groupby(['benchmark', 'case']):
        rows = rows.sort_values('date').reset_index(drop=True)
        if len(rows) != frozen['complete_days'] or rows.date.duplicated().any():
            raise ValueError(f'Incomplete supplemental calendar: {name}/{case}')
        valuation_only[name, case] = bool(rows.valuation_only.any())
        # A terminated book remains an obligation valuation, not an investment.
        # Undefined returns are retained and exclude the whole formal contrast.
        books[name, case] = rows[['date', 'strategy_return']].copy()
    for case in ('base', 'double_cost', 'execution_stress'):
        for rank in range(4):
            pieces = []
            for lock in locks:
                candidate = lock['finalists'][rank]
                daily = pd.read_csv(original/lock['fold']['id']/f'{candidate}-{case}'/'daily.csv', index_col=0)
                pieces.append(pd.DataFrame(dict(date=pd.to_datetime(daily.index, utc=True).normalize().tz_localize(None),
                                                strategy_return=daily['return'].to_numpy())))
            books[f'VALIDATION_RANK_{rank+1}', case] = pd.concat(pieces, ignore_index=True)
        calendar = books['VALIDATION_RANK_1', case].date
        books['CASH', case] = pd.DataFrame(dict(date=calendar, strategy_return=0.))
    # Four policies and cash, two perpetual benchmarks, all three cost cases.
    family_size = frozen['family_size']
    policy = SelectionPolicy(periods_per_year=frozen['annualization_days'],
        confidence=frozen['confidence'], resamples=frozen['bootstrap_repetitions'],
        block_days=frozen['bootstrap_block_days'], seed=frozen['bootstrap_seed'])
    summaries, comparisons, streams = [], [], []
    for (name, case), nav in books.items():
        investable = bool(np.isfinite(nav.strategy_return).all())
        summaries.append(dict(book=name, case=case, investable_full_calendar=investable,
            valuation_only_after_default=valuation_only.get((name, case), False),
            **(return_metrics(nav.strategy_return) if investable else {'days': len(nav)})))
        streams.append(nav.assign(book=name, case=case))
    benchmark_names = sorted(benchmark.benchmark.unique())
    if len(benchmark_names) != 2:
        raise ValueError('Expected exactly two separately frozen perpetual BH benchmarks')
    for case in ('base', 'double_cost', 'execution_stress'):
        for baseline in benchmark_names:
            right = books[baseline, case]
            for name in ('CASH', *(f'VALIDATION_RANK_{i}' for i in range(1, 5))):
                left = books[name, case]
                if not np.isfinite(right.strategy_return).all():
                    comparisons.append(dict(book=name, benchmark=baseline, case=case,
                        status='NONINVESTABLE_TERMINATED_BENCHMARK', family_size=family_size,
                        reason='Full calendar retained; unresolved obligation valuations are not executable investment returns'))
                    continue
                evidence = paired_evidence(left, right, policy, family_size)
                lm, rm = return_metrics(left.strategy_return), return_metrics(right.strategy_return)
                comparisons.append(dict(book=name, benchmark=baseline, case=case,
                    compounded_return_difference=lm['net_return']-rm['net_return'],
                    max_drawdown_difference=lm['max_drawdown']-rm['max_drawdown'],
                    objective_difference=objective(left.strategy_return, policy)-objective(right.strategy_return, policy),
                    evidence=evidence))
    valuation_rows = []
    for (name, case, fold), rows in benchmark.groupby(['benchmark', 'case', 'fold']):
        rows = rows.sort_values('date')
        valuation_rows.append(dict(benchmark=name, case=case, fold=fold,
            terminal_equity_usdt=float(rows.equity.iloc[-1]),
            terminal_pnl_usdt=float(rows.equity.iloc[-1]-frozen['capital_usdt_per_fold']),
            minimum_equity_usdt=float(rows.equity.min()),
            valuation_only_days=int(rows.valuation_only.sum()),
            interpretation='Unresolved obligation valuation, not investment performance'
                if rows.valuation_only.any() else 'Executable account marks'))
    pd.DataFrame(valuation_rows).to_csv(output/'benchmark-valuation.csv', index=False)
    pd.DataFrame(summaries).to_csv(output/'summary.csv', index=False)
    pd.concat(streams, ignore_index=True).to_csv(output/'daily-returns.csv', index=False)
    write_json(output/'paired-comparisons.json', dict(
        classification='HISTORICAL_REUSE_PSEUDO_OOS', family_size=family_size,
        confidence=policy.confidence, block_days=policy.block_days,
        resamples=policy.resamples, seed=policy.seed,
        promotion_permitted=False, comparisons=comparisons))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('original', 'supplement', 'output', 'contract'):
        parser.add_argument('--'+name, required=True, type=Path)
    args = parser.parse_args()
    compare(args.original, args.supplement, args.output, args.contract)
