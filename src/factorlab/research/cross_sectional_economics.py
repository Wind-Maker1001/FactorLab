"""Validation-selected economic replay using the existing shared paper account."""
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.research.cross_sectional_checkpoint import append_journal, load_completed
from factorlab.research.cross_sectional_parallel import bounded_results, stage_inputs

from factorlab.dataset.identity import file_hash
from factorlab.research.automatic import write_json
from factorlab.research.cross_sectional_combinations import combine_scores
from factorlab.research.cross_sectional_data import eligibility
from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
from factorlab.research.cross_sectional_factors import forward_labels
from factorlab.research.cross_sectional_portfolios_frozen import construct_targets
from factorlab.research.multi_mechanism_execution import replay


def replay_window(bars, funding, rules, targets, window, definition, case, *, capture_details=None,
                  output_level=None):
    start, end = map(pd.Timestamp, window)
    cost = definition['contract']['execution']
    portfolio = definition['contract']['portfolio']
    # Start each paired fold with the same cash and no inherited inventory.
    requested = targets.loc[(targets.index >= start-pd.Timedelta(hours=1)) & (targets.index < end)]
    wallet_options = ({'spot_symbols': portfolio['spot_symbols'],
                       'spot_capital': portfolio['spot_initial_capital_usdt']}
                      if 'spot_symbols' in portfolio else {})
    return replay(bars, requested, funding, rules, start, end-pd.Timedelta(hours=1),
        capital=portfolio['initial_capital_usdt'],
        fee_rate=cost['fee_rate']*case['fee_multiplier'],
        slippage_bps=cost['slippage_bps']*case['slippage_multiplier'],
        participation=cost['participation']*case['capacity_multiplier'],
        fill_ratio=case['fill_ratio'], delay_bars=case['delay_bars'],
        allow_short=True, allow_missing=True, capture_details=capture_details, output_level=output_level,
        adverse_hourly_rate_shift=case.get('adverse_hourly_rate_shift', 0.),
        reserve_policy=dict(trigger=portfolio['reserve_trigger_initial_capital_fraction'],
                            restore=portfolio['reserve_restore_initial_capital_fraction']),
        **wallet_options)


def economic_summary(result):
    if 'output_policy' in result:
        summary = result['summary']
        return dict(net_return=float(result['metrics']['total_return']),
            fees=result['metrics']['fees'], funding=result['metrics']['funding'],
            fully_liquidated=result['metrics']['fully_liquidated'],
            default=result['terminal']['termination'] == 'default_with_liability',
            max_gross=summary['max_gross'], mean_net=summary['mean_net'],
            trades=summary['trades'])
    daily = result['daily']
    return dict(net_return=float(result['metrics']['total_return']),
        fees=result['metrics']['fees'], funding=result['metrics']['funding'],
        fully_liquidated=result['metrics']['fully_liquidated'],
        default=result['terminal']['termination'] == 'default_with_liability',
        max_gross=float(daily.gross.max()), mean_net=float(daily.net.mean()),
        trades=len(result['fills']))


def save_replay(root, result):
    if 'output_policy' in result and not result['output_policy']['complete_audit']:
        raise ValueError('save_replay requires full output, not compact research evidence')
    root.mkdir(parents=True, exist_ok=False)
    result['daily'].to_csv(root/'daily.csv')
    result['fills'].to_csv(root/'fills.csv', index=False)
    pd.DataFrame(result['snapshots']).to_parquet(root/'snapshots.parquet')
    write_json(root/'terminal.json', {key: value.isoformat() if isinstance(value, datetime) else value
                                     for key, value in result['terminal'].items()})
    write_json(root/'summary.json', economic_summary(result))
    if 'output_policy' in result:
        write_json(root/'output-policy.json', result['output_policy'])
        write_json(root/'research-summary.json', result['summary'])
        write_json(root/'orders.json', json.loads(json.dumps([asdict(order) for order in result['orders']], default=str)))
    write_json(root/'attribution.json', result['attribution'])
    write_json(root/'execution-constraints.json',
               json.loads(json.dumps(result['execution_constraints'], default=str)))


def save_standard_replay(root, result):
    """Persist ordinary research tables without claiming a complete account audit."""
    root.mkdir(parents=True, exist_ok=False)
    result['daily'].to_csv(root/'daily.csv')
    result['fills'].to_csv(root/'fills.csv', index=False)
    write_json(root/'risk-events.json', json.loads(json.dumps(result['snapshots'], default=str)))
    write_json(root/'terminal.json', json.loads(json.dumps(result['terminal'], default=str)))
    write_json(root/'summary.json', result['summary'])
    write_json(root/'orders.json', json.loads(json.dumps([asdict(order) for order in result['orders']], default=str)))
    write_json(root/'attribution.json', result['attribution'])
    write_json(root/'output-policy.json', result['output_policy'])


def run_economic_validation(panel, definition, factor_root, output, *, workers=1, resume=False,
                            prepare_only=False):
    """Consume locked factors and save every validation attempt before testing."""
    if not 1 <= workers <= 16:
        raise ValueError('research worker count must lie in [1, 16]')
    factor_root, output = Path(factor_root), Path(output)
    output.mkdir(parents=True, exist_ok=resume)
    if resume:
        recorded = json.loads((output/'contract.json').read_text(encoding='utf-8'))
        if recorded != definition:
            raise ValueError('resume requires the unchanged economic contract')
    else:
        write_json(output/'contract.json', definition)
    receipt = dict(started_utc=datetime.now(timezone.utc).isoformat(),
        scope='HISTORICAL_OBSERVED_NOT_FRESH_OOS', status='RUNNING', workers=workers,
        runner_source_identity=file_hash(Path(__file__)),
        performance_source_identity={name: file_hash(Path(__file__).with_name(name)) for name in (
            'cross_sectional_portfolios_frozen.py', 'cross_sectional_parallel.py',
            'cross_sectional_checkpoint.py', 'multi_mechanism_execution.py')} | {
                'factorlab/metrics/risk.py': file_hash(Path(__file__).parents[1]/'metrics/risk.py')},
        factor_validation_lock_identity=file_hash(factor_root/'validation-locks.json'))
    if resume:
        with (output/'resume-consumption.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(receipt)+'\n')
    else:
        write_json(output/'consumption.json', receipt)
    contract = definition['contract']
    symbols = definition['eligible_symbols']
    all_bars, all_funding, all_rules, _ = prepare_execution_panel(panel, *contract['historical_scope'].split('/'))
    bars = {s: all_bars[s] for s in symbols}
    funding = {s: all_funding[s] for s in symbols}
    rules = {s: all_rules[s] for s in symbols}
    binding = dict(factor_validation_lock=file_hash(factor_root/'validation-locks.json'),
        scores={path.name: file_hash(path) for path in sorted((factor_root/'scores').glob('*.parquet'))},
        rules=rules, execution={},
        output_policy=dict(schema_version=1, validation='summary', capture='full'),
        implementations={name: file_hash(Path(__file__).with_name(name)) for name in (
            'cross_sectional_economics.py', 'cross_sectional_portfolios_frozen.py',
            'cross_sectional_combinations.py', 'cross_sectional_parallel.py',
            'multi_mechanism_execution.py')} | {
                'factorlab/metrics/risk.py': file_hash(Path(__file__).parents[1]/'metrics/risk.py')})
    for symbol in symbols:
        binding['execution'][symbol] = {
            name: hashlib.sha256(pd.util.hash_pandas_object(frame, index=True).to_numpy().tobytes()).hexdigest()
            for name, frame in (('bars', bars[symbol]), ('funding', funding[symbol]))}
    binding_path = output/'checkpoint-input-identity.json'
    if resume:
        if not binding_path.exists():
            raise ValueError('legacy checkpoint lacks immutable input binding; explicit source-qualified migration required')
        if json.loads(binding_path.read_text()) != binding:
            raise ValueError('checkpoint input identity changed')
    else:
        write_json(binding_path, binding)
    close = panel.field('close').reindex(columns=symbols)
    returns = close.pct_change(fill_method=None)
    volatility = returns.rolling(168, min_periods=168).std()
    locks = json.loads((factor_root/'validation-locks.json').read_text(encoding='utf-8'))
    scores = {path.stem: pd.read_parquet(path).reindex(columns=symbols)
              for path in (factor_root/'scores').glob('*.parquet')}
    # Market membership follows contemporaneous statistical qualification;
    # missing prices are not filled to construct the market return.
    settings = contract['universe']
    hourly_eligible = eligibility(panel, **{key: settings[key] for key in (
        'min_history_hours', 'liquidity_hours', 'min_quote_volume',
        'completeness_fraction', 'max_assets')}).reindex_like(close)
    market = returns.where(hourly_eligible).mean(axis=1)
    beta = returns.rolling(720, min_periods=720).cov(market).div(market.rolling(720, min_periods=720).var(), axis=0)
    labels = forward_labels(panel, 1).reindex(columns=symbols)
    base_case = next(case for case in contract['cost_cases'] if case['id'] == 'base')
    input_root = output/'parallel-inputs'
    if not input_root.exists():
        stage_inputs(input_root, bars, funding, rules, definition)
    for lock in locks:
        fold = lock['fold']
        root = output/fold['id']
        root.mkdir(exist_ok=resume)
        signals = {item['id']: scores[item['score']]*item['direction'] for item in lock['factors']}
        for method in definition['combinations']:
            if lock['factors']:
                combined, fitted = combine_scores(scores, lock['factors'], fold, labels,
                    method=method, alpha=contract['portfolio']['ridge_alpha'])
                signals['multi-'+method] = combined
                fit_path = root/(method+'-fit.json')
                if not fit_path.exists():
                    write_json(fit_path, fitted)
        completed, fragments = load_completed(root)
        journal = append_journal(root)
        if fragments:
            write_json(root/'interrupted-tail.json', {name: fragment.hex() for name, fragment in fragments.items()})
        target_root = root/'target-inputs'
        target_root.mkdir(exist_ok=True)
        tasks, identities, target_cache, aliases = [], [], {}, {}
        canonical = {}
        for signal_name, signal in signals.items():
            for candidate in definition['candidates']:
                identity = signal_name+'--'+candidate['id']
                identities.append(identity)
                target = construct_targets(signal, volatility.reindex(signal.index), beta.reindex(signal.index),
                                           **candidate['parameters'])
                target_cache[identity] = target
                # Exact byte identity within the same fold/window/cost/input contract.
                values = np.ascontiguousarray(target.to_numpy(dtype=float))
                key = hashlib.sha256(values.tobytes()).hexdigest()
                if key in canonical and not np.array_equal(values, target_cache[canonical[key]].to_numpy()):
                    raise ValueError('target digest collision')
                canonical.setdefault(key, identity)
                aliases.setdefault(key, []).append(dict(id=identity, signal=signal_name, candidate=candidate['id']))
                path = target_root/(key+'.npy')
                if not path.exists():
                    np.save(path, values, allow_pickle=False)
                if not (target_root/'index.npy').exists():
                    np.save(target_root/'index.npy', target.index.as_unit('ns').asi8, allow_pickle=False)
        for key, members in aliases.items():
            known = next((completed[item['id']] for item in members if item['id'] in completed), None)
            if known is not None:
                for member in members:
                    if member['id'] not in completed:
                        row = dict(known, **member, equivalent_to=known['id'])
                        with journal.open('a', encoding='utf-8') as stream:
                            stream.write(json.dumps(row, allow_nan=False)+'\n')
                            stream.flush()
                        completed[row['id']] = row
            else:
                tasks.append(dict(input_root=str(input_root.resolve()), target_root=str(target_root.resolve()),
                    target_key=key, window=fold['validation'], case=base_case, members=members))
        write_json(root/'parallel-task-manifest.json', dict(original_candidates=len(identities),
            unique_targets=len(aliases), completed_candidates=len(completed), remaining_unique_replays=len(tasks), tasks=tasks))
        if prepare_only:
            continue
        for task, outcome in bounded_results(tasks, workers):
            for member in task['members']:
                record = dict(**member, **outcome['summary'], timing=outcome['timing'],
                    research_summary=outcome['research_summary'], output_policy=outcome['output_policy'],
                    input_identity=outcome['identity'])
                if member['id'] != task['members'][0]['id']:
                    record['equivalent_to'] = task['members'][0]['id']
                with journal.open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps(record, allow_nan=False)+'\n')
                    stream.flush()
                completed[record['id']] = record
            print(json.dumps(dict(fold=fold['id'], completed=len(completed), total=len(identities))), flush=True)
        if set(completed) != set(identities):
            raise ValueError('candidate checkpoint identity set does not match frozen registry')
        records = [completed[identity] for identity in identities]
        valid = [row for row in records if row['fully_liquidated'] and not row['default']]
        selected = sorted(valid, key=lambda row: (-row['net_return'], row['id']))[:contract['portfolio']['max_validation_selected_finalists']]
        selection_path = root/'economic-validation-lock.json'
        if selection_path.exists():
            old_selection = json.loads(selection_path.read_text(encoding='utf-8'))
            if [row['id'] for row in old_selection['selected']] != [row['id'] for row in selected]:
                raise ValueError('resume changed locked candidate ranking')
        else:
            write_json(selection_path, dict(fold=fold,
                locked_utc=datetime.now(timezone.utc).isoformat(), selected=selected,
                selection_source='VALIDATION_NET_NAV_NOT_TEST_RESULTS', attempts=len(records)))
        for selected_row in selected:
            target = target_cache[selected_row['id']]
            target.to_parquet(root/(selected_row['id']+'-targets.parquet'))
            for case in contract['cost_cases']:
                if case['id'] == 'adverse_funding':
                    continue
                case_root = root/selected_row['id']/case['id']
                if (case_root/'summary.json').exists() and (case_root/'attribution.json').exists():
                    continue
                if case_root.exists():
                    raise ValueError(f'incomplete test artifacts require explicit recovery: {case_root}')
                result = replay_window(bars, funding, rules, target, fold['test'], definition, case)
                save_replay(case_root, result)
        print(json.dumps(dict(fold=fold['id'], validation_attempts=len(records), selected=len(selected))), flush=True)
    if prepare_only:
        write_json(output/'preparation-completed.json', dict(folds=len(locks), economic_paths_executed=0))
        return
    write_json(output/'execution-progress.json', dict(stage='VALIDATION_AND_THREE_EXECUTION_CASES_COMPLETED',
        adverse_funding_complete=False, benchmarks_complete=False, independent_audit_complete=False,
        historical_delivery_complete=False))
