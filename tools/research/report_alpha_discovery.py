"""Summarize registered P14-04 accounts and independently reconstruct flat cash."""
import argparse
import json
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd

from factorlab.dataset.identity import file_hash
from factorlab.metrics.robustness import RobustnessOptions, holm_adjust, mean_uncertainty
from factorlab.research.automatic import write_json
from factorlab.research.cross_sectional_audit import audit_replay
from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
from run_alpha_discovery import inputs, metrics


def summarize(study, batch, output):
    contract, panel = inputs(study)
    config = contract['config']
    start, end = config['windows']['test']
    _, funding, _, _ = prepare_execution_panel(panel, start, end)
    state = json.loads((batch/'state.json').read_text(encoding='utf-8'))
    selected = json.loads((study/'validation-selection-lock.json').read_text(encoding='utf-8'))['selected']
    output.mkdir(parents=True, exist_ok=False)
    returns, rows, audits, contributions = {}, [], {}, []
    capital = config['portfolio']['capital_usdt']
    for outcome in state['outcomes']:
        key = outcome['id']
        if outcome['state'] != 'SUCCEEDED':
            rows.append(dict(candidate=key, status=outcome['state'], reason=outcome.get('reason')))
            continue
        root = batch/key/'captures/0'
        daily = pd.read_csv(root/'daily.csv', index_col=0, parse_dates=True)
        fills = pd.read_csv(root/'fills.csv')
        terminal = json.loads((root/'terminal.json').read_text(encoding='utf-8'))
        summary = json.loads((root/'summary.json').read_text(encoding='utf-8'))
        attribution = pd.Series(json.loads((root/'attribution.json').read_text(encoding='utf-8')), dtype=float)
        result = dict(daily=daily, fills=fills, terminal=terminal, metrics=summary, residuals={})
        if summary['fully_liquidated']:
            audits[key] = audit_replay(result, funding, capital=capital,
                start=pd.Timestamp(start), end=pd.Timestamp(end))
        else:
            audits[key] = dict(passed=False, status='NONFLAT_TERMINAL_REQUIRES_RESIDUAL_VALUATION')
        performance = metrics(daily['return'])
        turnover = (fills.quantity*fills.reference_price).sum()/capital
        slippage = fills.slippage_usdt.sum()
        absolute = float(attribution.abs().sum())
        positive = float(attribution.clip(lower=0).sum())
        rows.append(dict(candidate=key, selected_finalist=key in selected, **performance,
            fees_usdt=summary['fees'], funding_usdt=summary['funding'], slippage_usdt=float(slippage),
            trading_cost_usdt=float(summary['fees']+slippage),
            traded_notional_over_initial_capital=float(turnover), trades=len(fills),
            mean_gross=float(daily.gross.mean()), mean_net=float(daily.net.mean()),
            fully_liquidated=summary['fully_liquidated'], default=summary['default'],
            max_absolute_pnl_share=float(attribution.abs().max()/absolute) if absolute else 0.,
            max_positive_profit_share=float(attribution.max()/positive) if positive else None,
            top_absolute_contributor=attribution.abs().idxmax(),
            nav_pnl_attribution_error_usdt=float(abs(attribution.sum()-(daily.equity.iloc[-1]-capital))),
            audit_passed=audits[key]['passed']))
        contributions.extend(dict(candidate=key, symbol=symbol, pnl_usdt=float(value))
            for symbol, value in attribution.items())
        returns[key] = daily['return']
        daily.to_csv(output/(key+'-account-daily.csv'))
    table = pd.DataFrame(rows)
    if 'DYNAMIC_EQUAL_WEIGHT' in returns:
        benchmark = returns['DYNAMIC_EQUAL_WEIGHT']
        baseline = metrics(benchmark)
        for index, row in table.iterrows():
            if row.candidate in returns:
                perf = metrics(returns[row.candidate], benchmark)
                table.loc[index, 'market_beta'] = perf.get('market_beta')
                if perf['status'] == baseline['status'] == 'OK':
                    table.loc[index, 'annual_excess_over_equal_weight'] = perf['annual_return']-baseline['annual_return']
    inference = []
    options = RobustnessOptions(holding_days=config['horizon_days'], **config['inference'])
    for mechanism in config['mechanisms']:
        key, control = mechanism['id'], mechanism['control']
        if key in returns and control in returns:
            difference = returns[key]-returns[control]
            inference.append(dict(candidate=key, control=control,
                **mean_uncertainty(difference.to_numpy(), signal_dates=len(difference),
                    options=options, identity='p14-04/account/'+key+'/excess')))
    evidence = pd.DataFrame(inference)
    if len(evidence):
        evidence['holm_p_value'] = holm_adjust(evidence.hac_p_value, family_size=12)
    evidence.to_csv(output/'account-incremental-inference.csv', index=False)
    stability = []
    for key, values in returns.items():
        for date, group in values.groupby(pd.Grouper(freq='90D', origin=pd.Timestamp(start))):
            stability.append(dict(candidate=key, start=date.isoformat(), **metrics(group)))
    pd.DataFrame(stability).to_csv(output/'account-fixed-policy-stability.csv', index=False)
    table.to_csv(output/'account-summary.csv', index=False)
    pd.DataFrame(contributions).to_csv(output/'account-contributions.csv', index=False)
    write_json(output/'account-audits.json', audits)
    # Relative artifact receipts publish input identities without machine paths.
    public = {key: value for key, value in contract.items()
        if key not in ('data_root', 'terminal_funding_root')}
    public['runtime_binding'] = 'Supply original normalized main and adjacent terminal funding roots via CLI.'
    write_json(output/'frozen-contract.json', public)
    for name in ('validation-selection-lock.json', 'test-reveal.json', 'execution-qualification.json'):
        shutil.copyfile(study/name, output/name)
    source_rows = json.loads((study/'source-qualification.json').read_text(encoding='utf-8'))
    for row in source_rows:
        row['collector_errors'] = [{k: error[k] for k in ('dataset', 'type', 'reason') if k in error}
                                   for error in row['collector_errors']]
    write_json(output/'source-qualification.json', source_rows)
    for window in ('research', 'validation', 'test'):
        destination = output/window
        destination.mkdir()
        for name in ('inference.csv', 'screen-summary.csv', 'screen-errors.json',
                     'fixed-policy-stability.csv', 'score-correlations.csv'):
            shutil.copyfile(study/window/name, destination/name)
    shutil.copyfile(study/'test/concentration-exclusions.csv', output/'test/concentration-exclusions.csv')
    artifacts = {p.relative_to(output).as_posix(): file_hash(p) for p in output.rglob('*') if p.is_file()}
    write_json(output/'artifact-manifest.json', dict(study='P14-04', artifacts=artifacts,
        account_batch_state=state['state'], original_contract_sha256=file_hash(study/'contract.json'),
        fresh_independent_oos=False, selected_before_test=selected))
    print(table.to_string(index=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--study', type=Path, required=True)
    parser.add_argument('--batch', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    summarize(args.study, args.batch, args.output)


if __name__ == '__main__':
    main()
