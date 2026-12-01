"""Frozen P16 liquidity-conditioned carry over registered shared accounts."""
from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.compute.operators import beta as market_beta, returns as price_returns
from factorlab.dataset.identity import file_hash
from factorlab.metrics.robustness import RobustnessOptions, mean_uncertainty
from factorlab.research.alpha_discovery import signed_targets
from factorlab.research.alpha_workflow import source_hash, SOURCES
from factorlab.research.automatic import write_json
from factorlab.research.cross_sectional_data import PreparedMarketPanel, eligibility, load_public_panel
from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
from factorlab.research.cross_sectional_factors import factors, definitions
from factorlab.research.data_versions import DataVersionStore

CANDIDATE = 'liquidity_conditioned_carry'
CONTROLS = ('negative_funding_sum_168', 'liquidity_only')
NAMES = (CANDIDATE, *CONTROLS)
WINDOWS = ('research', 'validation', 'test')


def scores(panel, allowed):
    """Average-tie liquidity ranks use only the decision-time eligible universe."""
    panel = PreparedMarketPanel(panel, ('close', 'quote_volume', 'volume', 'high', 'low'))
    funding = factors(panel, allowed, [s for s in definitions() if s['id'] == 'funding_sum_168'])['funding_sum_168']
    amount = panel.field('quote_volume').reindex_like(allowed).shift(1).rolling(720).sum()
    low = 1 - amount.where(allowed).rank(axis=1, method='average', pct=True)
    negative = -funding
    output = {CANDIDATE: negative * low, CONTROLS[0]: negative, CONTROLS[1]: low}
    returns = price_returns(panel.field('close').reindex_like(allowed))
    beta = market_beta(returns, returns.where(allowed).mean(axis=1), 720)
    return ({key: value.replace([np.inf, -np.inf], np.nan).where(allowed)
             for key, value in output.items()}, returns.rolling(720).std(), beta)


def freeze(config_path, data, output, commit, version=None, terminal_funding=None):
    config_path, data, output = map(Path, (config_path, data, output))
    protocol = json.loads(config_path.read_text(encoding='utf-8'))
    original_path = config_path.parent.parent.parent / protocol['original_config']
    config = json.loads(original_path.read_text(encoding='utf-8'))
    config.update(windows=protocol['liquidity_carry']['windows'], inference=protocol['inference'],
                  primary_family=protocol['primary_family'])
    if protocol['liquidity_carry']['id'] != CANDIDATE or tuple(protocol['liquidity_carry']['controls']) != CONTROLS:
        raise ValueError('Protocol factor identities differ from implemented formulas')
    if config['primary_family']['size'] != 18 or set(config['windows']) != set(WINDOWS):
        raise ValueError('P16 requires three frozen windows and the complete 18-test family')
    options = RobustnessOptions(holding_days=3, **config['inference'])
    if (options.hac_lags, options.bootstrap_block_days, options.bootstrap_repetitions) != (20, 20, 2000):
        raise ValueError('P16 inference must use HAC-20 and 2000 twenty-day blocks')
    if (data/'versions').is_dir():
        manifest = DataVersionStore(data).manifest(version)
        version = manifest['version_id']
        identities = {'versions/'+version+'.json': file_hash(data/'versions'/(version+'.json'))}
        identities.update({p['path']: p['sha256'] for p in manifest['partitions'].values()})
        symbols = manifest['symbols']
    else:
        manifest = json.loads((data/'qualification_manifest.json').read_text(encoding='utf-8'))
        symbols = manifest['symbols']
        paths = [data/'qualification_manifest.json']
        for symbol in symbols:
            paths.extend(data/symbol/name for name in ('bars_1h.parquet', 'funding.parquet'))
            rules = data/symbol/'current_rules.json'
            if rules.exists():
                paths.append(rules)
        identities = {p.relative_to(data).as_posix(): file_hash(p) for p in paths}
    if set(symbols) != set(config['data']['symbols']):
        raise ValueError('Acquired universe differs from frozen protocol')
    sources = set(SOURCES) | {'factorlab/research/p16_liquidity_carry.py',
        'factorlab/factors/market.py', 'factorlab/factors/registry_v2.py',
        'factorlab/research/cross_sectional_economic_data.py',
        'factorlab/research/cross_sectional_economics.py',
        'factorlab/research/cross_sectional_parallel.py', 'factorlab/metrics/robustness.py',
        'factorlab/portfolio/construction.py', 'factorlab/research/data_versions.py'}
    contract = dict(status='FROZEN_BEFORE_NEW_FACTOR_OUTCOMES', config=config,
        protocol=protocol, original_config_sha256=file_hash(original_path),
        config_sha256=file_hash(config_path), data_root=str(data.resolve()), version=version,
        input_identity=identities, source_identity={name: source_hash(name) for name in sorted(sources)},
        source_lineage=manifest.get('source_identity'), code_commit=commit,
        frozen_utc=datetime.now(timezone.utc).isoformat(), names=NAMES,
        historical_research_is_fresh_oos=False)
    if terminal_funding is not None:
        terminal = Path(terminal_funding)
        terminal_paths = [terminal/'qualification_manifest.json']
        terminal_paths.extend(terminal/s/'funding.parquet' for s in symbols)
        contract['terminal_funding_root'] = str(terminal.resolve())
        contract['terminal_funding_identity'] = {p.relative_to(terminal).as_posix(): file_hash(p) for p in terminal_paths}
    output.mkdir(parents=True, exist_ok=True)
    with (output/'contract.json').open('x', encoding='utf-8') as stream:
        json.dump(contract, stream, indent=2)
    return contract


def inputs(output):
    contract = json.loads((Path(output)/'contract.json').read_text(encoding='utf-8'))
    data = Path(contract['data_root'])
    for name, digest in contract['input_identity'].items():
        if file_hash(data/name) != digest:
            raise ValueError('Frozen input changed: '+name)
    for name, digest in contract['source_identity'].items():
        if source_hash(name) != digest:
            raise ValueError('Frozen source changed: '+name)
    panel = load_public_panel(data, contract['version'])
    if 'terminal_funding_root' in contract:
        terminal = Path(contract['terminal_funding_root'])
        for name, digest in contract['terminal_funding_identity'].items():
            if file_hash(terminal/name) != digest:
                raise ValueError('Frozen terminal funding changed: '+name)
        boundary = pd.Timestamp(contract['config']['data']['end'])
        for symbol, events in panel.funding.items():
            tail = pd.read_parquet(terminal/symbol/'funding.parquet').rename(columns={
                'funding_time': 'timestamp', 'funding_rate': 'rate', 'mark_price': 'mark'})
            tail['timestamp'] = pd.to_datetime(tail.timestamp, utc=True)
            tail[['rate', 'mark']] = tail[['rate', 'mark']].astype(float)
            panel.funding[symbol] = pd.concat([events.loc[events.timestamp < boundary],
                tail.loc[tail.timestamp >= boundary]], ignore_index=True)
    return contract, panel


def export(output, workers=1):
    output = Path(output)
    contract, panel = inputs(output)
    config = contract['config']
    allowed = eligibility(panel, **config['universe'])
    values, volatility, beta = scores(panel, allowed)
    decisions = allowed.index[allowed.index.hour == config['decision_hour_utc']]
    _, _, _, qualification = prepare_execution_panel(panel, config['windows']['research'][0], config['data']['end'])
    executable = [row['symbol'] for row in qualification if row['status'] != 'NO_EXECUTION_RULE_IDENTITY']
    target = {}
    for name, score in values.items():
        score = score.reindex(index=decisions, columns=executable)
        score = score.where(score.notna().sum(axis=1).ge(config['minimum_assets']), axis=0)
        target[name] = signed_targets(score, volatility.reindex_like(score), beta.reindex_like(score), config['portfolio'])
    root = output/'registered'
    root.mkdir()
    pd.DataFrame(panel.qualification).to_json(root/'source-qualification.json', orient='records', date_format='iso', indent=2)
    cost, portfolio = config['execution'], config['portfolio']
    registry_contract = dict(execution=cost, portfolio=dict(initial_capital_usdt=portfolio['capital_usdt'],
        reserve_trigger_initial_capital_fraction=portfolio['reserve_trigger'],
        reserve_restore_initial_capital_fraction=portfolio['reserve_restore']))
    tasks = []
    for window in WINDOWS:
        start, end = config['windows'][window]
        bars, funding, rules, qualification = prepare_execution_panel(panel, start, end)
        write_json(root/(window+'-qualification.json'), qualification)
        # Unresolved marks and exits remain in the bundle for the account's rejection/audit.
        symbols = sorted(bars)
        if not symbols:
            raise ValueError('No execution-rule-qualified assets in '+window)
        arrays = dict(timestamps=bars[symbols[0]].index.as_unit('ns').asi8)
        for symbol in symbols:
            arrays['bars_'+symbol] = bars[symbol].to_numpy(dtype=float)
            events = funding[symbol]
            arrays['funding_'+symbol] = np.column_stack([pd.DatetimeIndex(events.timestamp).as_unit('ms').asi8, events.rate, events.mark])
        for name in NAMES:
            task_id = window+'--'+name
            selected = target[name].reindex(columns=symbols, fill_value=0)
            arrays['target_timestamps'] = selected.index.as_unit('ns').asi8
            arrays['targets_a'] = selected.to_numpy(dtype=float)
            data_path = root/(task_id+'.npz')
            np.savez(data_path, **arrays)
            replays = [dict(id=task_id+'--'+case['id'], target_key='a',
                window=[start, end], case=case, capture_details=True) for case in config['cost_cases']]
            definition = dict(status='FROZEN', code_commit=contract['code_commit'],
                data_sha256=file_hash(data_path), symbols=symbols,
                data_shape=dict(rows=len(arrays['timestamps']), assets=len(symbols)), rules=rules,
                contract=registry_contract, replays=replays, study_contract_sha256=file_hash(output/'contract.json'))
            write_json(root/(task_id+'.json'), definition)
            tasks.append(dict(id=task_id, entry='multi_mechanism', parameters=dict(stage='cross_sectional_replay', workers=workers),
                inputs=dict(definition=task_id+'.json', data=task_id+'.npz'), device='cpu', memory_budget_mb=8192,
                gpu_memory_limit_mb=None, timeout_seconds=57600,
                outputs=['cross-sectional-replays.json'] + [f'captures/{i}/{filename}'
                    for i in range(len(replays)) for filename in ('daily.csv', 'fills.csv', 'audit.json')]))
    write_json(root/'manifest.json', dict(schema_version=1, commit=contract['code_commit'], timeout_seconds=172800, budget_cu=0, tasks=tasks))
    return root/'manifest.json'


def report(output, results):
    """Retain all six primary cells, including failed/missing registered accounts.

    Whole-family Holm adjustment belongs to the combined three-line P16 report;
    these six p-values alone cannot determine its ordered eighteen-test correction.
    """
    output, results = Path(output), Path(results)
    contract = json.loads((output/'contract.json').read_text(encoding='utf-8'))
    config = contract['config']
    options = RobustnessOptions(holding_days=3, **config['inference'])
    accounts, evidence = [], []
    for window in WINDOWS:
        daily = {}
        for name in NAMES:
            task_id = window+'--'+name
            definition_path = output/'registered'/(task_id+'.json')
            definition = json.loads(definition_path.read_text(encoding='utf-8'))
            paths = list((results/task_id).rglob('cross-sectional-replays.json'))
            if len(paths) > 1:
                raise ValueError('Ambiguous registered result for '+task_id)
            run = json.loads(paths[0].read_text(encoding='utf-8')) if paths else {'paths': []}
            outcomes = {p['id']: p for p in run['paths']}
            for ordinal, row in enumerate(definition['replays']):
                outcome = outcomes.get(row['id'])
                accounts.append(dict(id=row['id'], status='MISSING_ACCOUNT' if outcome is None else 'RETURNED', outcome=outcome))
                if outcome is not None:
                    capture = paths[0].parent/'captures'/str(ordinal)
                    from factorlab.research.cross_sectional_remediation import audit_capture
                    from factorlab.research.multi_mechanism import load_panel
                    _, funding = load_panel(output/'registered'/(task_id+'.npz'), definition)
                    audit = audit_capture(capture, row, funding, definition)
                    accounts[-1]['audit'] = audit
                    if not audit['passed']:
                        accounts[-1]['status'] = 'AUDIT_FAILED'
                    elif row['case']['id'] == 'base':
                        frame = pd.read_csv(capture/'daily.csv', index_col=0, parse_dates=True)
                        frame.index = pd.to_datetime(frame.index, utc=True).normalize()
                        daily[name] = frame['return']
        start, end = map(pd.Timestamp, config['windows'][window])
        calendar = pd.date_range(start, end, freq='D', inclusive='left')
        for control in CONTROLS:
            if CANDIDATE in daily and control in daily:
                excess = daily[CANDIDATE].reindex(calendar) - daily[control].reindex(calendar)
                result = mean_uncertainty(excess.to_numpy(), signal_dates=len(calendar), options=options,
                    identity='p16-r01/liquidity/'+window+'/'+control)
            else:
                result = dict(status='MISSING_ACCOUNT', hac_p_value=None)
            two_sided = result['hac_p_value']
            primary_p = None
            if two_sided is not None and np.isfinite(two_sided):
                primary_p = two_sided/2 if result['mean'] > 0 else 1-two_sided/2
            evidence.append(dict(line='liquidity_carry', window=window, candidate=CANDIDATE,
                control=control, metric='base_account_daily_net_excess',
                primary_p_value=primary_p, alternative='GREATER_THAN_ZERO', **result))
    result = dict(contract_sha256=file_hash(output/'contract.json'), primary_family_size=18,
        primary=json.loads(pd.DataFrame(evidence).to_json(orient='records', double_precision=15)),
        accounts=accounts, cost_cases='DESCRIPTIVE_ONLY',
        holm_status='PENDING_COMBINED_THREE_LINE_FAMILY', historical_research_is_fresh_oos=False)
    write_json(output/'account-report.json', result)
    return result
