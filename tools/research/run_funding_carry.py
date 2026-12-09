"""Research entry points for independently attributed funding carry accounts."""
import argparse
from datetime import datetime, timezone
import json
from hashlib import sha256
import subprocess
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd

from factorlab.dataset.identity import file_hash
from factorlab.research.automatic import write_json
from factorlab.research.cross_sectional_audit import audit_replay
from factorlab.research.cross_sectional_data import load_public_panel
from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
from factorlab.research.funding_carry import append_observations, price_attribution




def attribute(args):
    contract = json.loads((args.study / 'contract.json').read_text(encoding='utf-8'))
    config = contract['config']
    strategy = config['strategy']
    start, end = config['windows']['test']
    panel = load_public_panel(Path(contract['data_root']))
    terminal = Path(contract['terminal_funding_root'])
    boundary = pd.Timestamp(config['data']['end'])
    for symbol, events in panel.funding.items():
        tail = pd.read_parquet(terminal / symbol / 'funding.parquet').rename(columns={
            'funding_time': 'timestamp', 'funding_rate': 'rate', 'mark_price': 'mark'})
        tail['timestamp'] = pd.to_datetime(tail.timestamp, utc=True)
        tail[['rate', 'mark']] = tail[['rate', 'mark']].astype(float)
        panel.funding[symbol] = pd.concat([events.loc[events.timestamp < boundary],
            tail.loc[tail.timestamp >= boundary]], ignore_index=True)
    _, funding, _, _ = prepare_execution_panel(panel, start, end)
    args.output.mkdir(parents=True, exist_ok=False)
    summaries = []
    for case, batch in [('base', args.base), ('double_cost', args.double_cost),
                        ('execution_stress', args.execution_stress)]:
        root = batch / strategy / 'captures' / '0'
        fills = pd.read_csv(root / 'fills.csv')
        result = dict(fills=fills,
            terminal=json.loads((root / 'terminal.json').read_text(encoding='utf-8')),
            metrics=json.loads((root / 'summary.json').read_text(encoding='utf-8')),
            residuals={})
        audit = audit_replay(result, funding, capital=config['portfolio']['capital_usdt'],
                             start=start, end=end)
        if not audit['passed']:
            raise ValueError(f'{case}: independent account audit failed: {audit}')
        prices = price_attribution(fills)
        actual = float(prices.actual_price_pnl.sum())
        reference = float(prices.reference_price_pnl.sum())
        slippage = float(prices.slippage.sum())
        fees = float(prices.fees.sum())
        funding_pnl = audit['reconstructed_funding']
        net = result['terminal']['equity'] - config['portfolio']['capital_usdt']
        error = actual + funding_pnl - fees - net
        if abs(error) > 1e-6 or abs(reference - slippage - actual) > 1e-6:
            raise ValueError(f'{case}: independent price attribution failed')
        prices.to_csv(args.output / f'{case}-side-price-attribution.csv')
        write_json(args.output / f'{case}-independent-audit.json', audit)
        summaries.append(dict(case=case, strategy=strategy,
            actual_price_pnl_usdt=actual, reference_price_pnl_usdt=reference,
            slippage_usdt=slippage, fees_usdt=fees, funding_usdt=funding_pnl,
            net_pnl_usdt=net, accounting_error_usdt=error,
            evidence='ORIGINAL_CAPTURE_REATTRIBUTION_NOT_NEW_ACCOUNT_REPLAY'))
    write_json(args.output / 'attribution-summary.json', summaries)
    print(json.dumps(summaries), flush=True)


def freeze(args):
    root = Path(__file__).resolve().parents[2]
    config = json.loads(args.config.read_text(encoding='utf-8'))
    original = root / config['original_config']
    committed_original = subprocess.check_output(
        ['git', 'show', config['baseline_commit'] + ':' + config['original_config']], cwd=root)
    if sha256(committed_original).hexdigest() != config['original_config_sha256']:
        raise ValueError('original committed configuration differs from declared identity')
    if json.loads(original.read_text(encoding='utf-8')) != json.loads(committed_original):
        raise ValueError('working configuration differs from original strategy parameters')
    sources = [original, args.config.resolve(), root / 'tools/research/run_funding_carry.py',
               root / 'tools/research/run_alpha_discovery.py',
               root / 'tools/research/evaluate_funding_carry.py',
               root / 'tools/research/update_research_data.py',
               root / 'src/factorlab/research/data_versions.py',
               root / 'src/factorlab/trading/paper.py', root / 'src/factorlab/trading/contracts.py',
               root / 'src/factorlab/research/cross_sectional_economic_data.py',
               root / 'src/factorlab/research/cross_sectional_economics.py']
    sources.extend(root / 'src/factorlab/research' / name for name in (
        'alpha_discovery.py', 'cross_sectional_data.py', 'cross_sectional_factors.py',
        'cross_sectional_portfolios.py', 'multi_mechanism_execution.py', 'funding_carry.py'))
    contract = dict(study=config['study'], config=config,
        original_config=json.loads(original.read_text(encoding='utf-8')),
        frozen_utc=datetime.now(timezone.utc).isoformat(),
        code_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip(),
        source_identity={path.relative_to(root).as_posix(): file_hash(path) for path in sources},
        account_activated_utc=None, independent_start_utc=None,
        fresh_complete_days=0, state='PROTOCOL_FROZEN_ACCOUNT_NOT_ACTIVATED')
    args.output.mkdir(parents=True, exist_ok=False)
    write_json(args.output / 'prospective-contract.json', contract)
    print(json.dumps(contract), flush=True)


def activate(args):
    contract = json.loads((args.protocol / 'prospective-contract.json').read_text(encoding='utf-8'))
    root = Path(__file__).resolve().parents[2]
    for name, identity in contract['source_identity'].items():
        if file_hash(root / name) != identity:
            raise ValueError('frozen source changed before activation: ' + name)
    panel = load_public_panel(args.data, version=args.version)
    now = pd.Timestamp.now(tz='UTC')
    start = now.normalize() + pd.Timedelta(days=1)
    receipt = dict(study=contract['config']['study'], account_id=contract['config']['shadow_account_id'],
        protocol_sha256=file_hash(args.protocol / 'prospective-contract.json'),
        activated_utc=now.isoformat(), independent_start_utc=start.isoformat(),
        first_decision_utc=(start-pd.Timedelta(hours=1)).isoformat(),
        data_root=str(args.data.resolve()), data_version=args.version,
        source_observed_through={symbol: frame.index.max().isoformat()
                                 for symbol, frame in panel.bars.items()},
        state='ACTIVATED_AWAITING_FIRST_EXECUTABLE_DECISION', fresh_complete_days=0,
        execution='ORIGINAL_ENGINE_NONLIQUIDATING_OBSERVATION',
        extension='REPLAY_FROM_FIXED_START_WITH_VERSION_BOUND_INPUTS',
        initial_cash_usdt=contract['config']['capital_usdt'], initial_positions={})
    with (args.protocol / 'activation.json').open('x', encoding='utf-8') as stream:
        json.dump(receipt, stream, indent=2)
    print(json.dumps(receipt), flush=True)


def observe(args):
    from factorlab.research.alpha_discovery import make_targets
    from factorlab.research.cross_sectional_economics import save_replay
    from factorlab.research.multi_mechanism_execution import replay
    root = Path(__file__).resolve().parents[2]
    contract = json.loads((args.protocol / 'prospective-contract.json').read_text(encoding='utf-8'))
    for name, identity in contract['source_identity'].items():
        if file_hash(root / name) != identity:
            raise ValueError('frozen source changed: ' + name)
    activation = json.loads((args.protocol / 'activation.json').read_text(encoding='utf-8'))
    data_root = Path(activation['data_root'])
    vintages = []
    prior_receipt = None
    if args.previous is not None:
        prior_receipt = json.loads((args.previous / 'observation.json').read_text(encoding='utf-8'))
        if prior_receipt['activation_sha256'] != file_hash(args.protocol / 'activation.json'):
            raise ValueError('previous observation belongs to a different activation')
        vintages = prior_receipt['input_vintages']
    latest = load_public_panel(data_root, version=args.version)
    if vintages:
        panel = load_public_panel(data_root, version=vintages[0]['version'])
        for previous, vintage in zip(vintages, vintages[1:]):
            panel = append_observations(panel, load_public_panel(data_root, version=vintage['version']),
                                        previous['end_exclusive_utc'])
        panel = append_observations(panel, latest, vintages[-1]['end_exclusive_utc'])
    else:
        panel = latest
    start = pd.Timestamp(activation['independent_start_utc'])
    end = pd.Timestamp(args.end)
    if end <= start or end != end.floor('h') or end > pd.Timestamp.now(tz='UTC').floor('h'):
        raise ValueError('observation requires completed hours after independent start')
    if vintages and end <= pd.Timestamp(vintages[-1]['end_exclusive_utc']):
        raise ValueError('an observation update must extend its previous cutoff')
    vintages = [*vintages, dict(version=args.version, end_exclusive_utc=end.isoformat())]
    strategy = contract['config']['strategy']
    config = dict(contract['original_config'])
    config['data_range'] = [start.isoformat(), end.isoformat()]
    _, targets, _, qualification = make_targets(panel, config)
    bars, funding, rules, _ = prepare_execution_panel(panel, start, end)
    original = config['execution']
    portfolio = config['portfolio']
    result = replay(bars, targets[strategy], funding, rules, start,
        end-pd.Timedelta(hours=1), capital=portfolio['capital_usdt'],
        fee_rate=original['fee_rate'], slippage_bps=original['slippage_bps'],
        participation=original['participation'], allow_short=True, allow_missing=True,
        reserve_policy=dict(trigger=portfolio['reserve_trigger'], restore=portfolio['reserve_restore']),
        output_level='full', liquidate_terminal=False)
    save_replay(args.output, result)
    audits = {}
    audits[strategy] = audit_replay(result, funding, capital=portfolio['capital_usdt'],
        start=start, end=end)
    for name in ('DYNAMIC_EQUAL_WEIGHT', 'DYNAMIC_INVERSE_VOLATILITY'):
        comparison = replay(bars, targets[name], funding, rules, start,
            end-pd.Timedelta(hours=1), capital=portfolio['capital_usdt'],
            fee_rate=original['fee_rate'], slippage_bps=original['slippage_bps'],
            participation=original['participation'], allow_short=True, allow_missing=True,
            reserve_policy=dict(trigger=portfolio['reserve_trigger'], restore=portfolio['reserve_restore']),
            output_level='full', liquidate_terminal=False)
        save_replay(args.output / 'benchmarks' / name, comparison)
        audits[name] = audit_replay(comparison, funding, capital=portfolio['capital_usdt'],
            start=start, end=end)
    write_json(args.output / 'independent-audits.json', audits)
    if not all(audit['passed'] for audit in audits.values()):
        raise ValueError('prospective account reconstruction failed')
    write_json(args.output / 'observation.json', dict(
        observed_utc=datetime.now(timezone.utc).isoformat(), data_version=args.version,
        input_vintages=vintages, previous_observation_sha256=(
            file_hash(args.previous / 'observation.json') if args.previous is not None else None),
        activation_sha256=file_hash(args.protocol / 'activation.json'),
        start_utc=start.isoformat(), end_exclusive_utc=end.isoformat(),
        fresh_complete_days=int((end-start)//pd.Timedelta(days=1)),
        qualification=qualification, liquidate_terminal=False,
        financial_status='ACCUMULATING_NOT_CONFIRMED'))
    from evaluate_funding_carry import evaluate
    evaluate(args.protocol, args.output, args.output / 'evaluation.json')
    print(json.dumps(result['metrics']), flush=True)


def tick(args):
    from argparse import Namespace
    from update_research_data import main as update_data
    from factorlab.research.data_versions import DataVersionStore
    activation = json.loads((args.protocol / 'activation.json').read_text(encoding='utf-8'))
    contract = json.loads((args.protocol / 'prospective-contract.json').read_text(encoding='utf-8'))
    end = pd.Timestamp.now(tz='UTC').floor('h')
    output = args.protocol / 'observations' / end.strftime('%Y%m%dT%H%M%SZ')
    if (output / 'observation.json').exists() or (output / 'waiting.json').exists():
        print(json.dumps(dict(state='ALREADY_OBSERVED', end_utc=end.isoformat())), flush=True)
        return
    data_root = Path(activation['data_root'])
    store = DataVersionStore(data_root)
    parent = store.manifest()['version_id']
    version = update_data(['update', '--root', str(data_root), '--parent', parent,
        '--collect', '--symbols', *contract['original_config']['data']['symbols'],
        '--start', pd.Timestamp(activation['activated_utc']).normalize().isoformat(),
        '--end', end.isoformat(), '--max-requests', '180', '--max-seconds', '600'])
    ticks = args.protocol / 'observations'
    ticks.mkdir(exist_ok=True)
    output = ticks / end.strftime('%Y%m%dT%H%M%SZ')
    previous = sorted(path.parent for path in ticks.glob('*/observation.json'))
    if previous:
        last = json.loads((previous[-1] / 'observation.json').read_text())
        if pd.Timestamp(last['end_exclusive_utc']) == end:
            print(json.dumps(dict(state='ALREADY_OBSERVED', end_utc=end.isoformat())), flush=True)
            return
    if end <= pd.Timestamp(activation['independent_start_utc']):
        output.mkdir(exist_ok=False)
        write_json(output / 'waiting.json', dict(state='AWAITING_FIRST_COMPLETED_EXECUTION_HOUR',
            observed_utc=datetime.now(timezone.utc).isoformat(), data_version=version['version_id'],
            independent_start_utc=activation['independent_start_utc'], fresh_complete_days=0,
            initial_cash_usdt=activation['initial_cash_usdt'], positions={}))
        print(json.dumps(dict(state='AWAITING_FIRST_COMPLETED_EXECUTION_HOUR',
                             data_version=version['version_id'], fresh_complete_days=0)), flush=True)
        return
    observe(Namespace(protocol=args.protocol, version=version['version_id'],
        previous=previous[-1] if previous else None, end=end.isoformat(), output=output))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='stage', required=True)
    historical = commands.add_parser('attribute')
    historical.add_argument('--study', type=Path, required=True)
    historical.add_argument('--base', type=Path, required=True)
    historical.add_argument('--double-cost', type=Path, required=True)
    historical.add_argument('--execution-stress', type=Path, required=True)
    historical.add_argument('--output', type=Path, required=True)
    historical.set_defaults(run=attribute)
    protocol = commands.add_parser('freeze')
    protocol.add_argument('--config', type=Path, required=True)
    protocol.add_argument('--output', type=Path, required=True)
    protocol.set_defaults(run=freeze)
    observation = commands.add_parser('observe')
    observation.add_argument('--protocol', type=Path, required=True)
    observation.add_argument('--previous', type=Path)
    observation.add_argument('--version', required=True)
    observation.add_argument('--end', required=True)
    observation.add_argument('--output', type=Path, required=True)
    observation.set_defaults(run=observe)
    scheduled = commands.add_parser('tick')
    scheduled.add_argument('--protocol', type=Path, required=True)
    scheduled.set_defaults(run=tick)
    activation = commands.add_parser('activate')
    activation.add_argument('--protocol', type=Path, required=True)
    activation.add_argument('--data', type=Path, required=True)
    activation.add_argument('--version', required=True)
    activation.set_defaults(run=activate)
    args = parser.parse_args()
    args.run(args)


if __name__ == '__main__':
    main()
