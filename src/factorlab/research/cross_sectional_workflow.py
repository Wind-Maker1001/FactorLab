"""Reproducible P11-05 data qualification and frozen factor research."""
import argparse
from importlib.resources import files
from datetime import datetime, timezone
import json
from pathlib import Path

import pandas as pd

from factorlab.research.cross_sectional_data import load_public_panel, eligibility


def save(path, value):
    path.write_text(json.dumps(value, indent=2, default=str, allow_nan=False)+'\n', encoding='utf-8')


def qualify(data, output):
    panel = load_public_panel(data)
    output.mkdir(parents=True, exist_ok=False)
    qualification = pd.DataFrame(panel.qualification)
    qualification.to_json(output/'qualification.json', orient='records', indent=2, date_format='iso')
    close = panel.field('close')
    amount = panel.field('quote_volume')
    daily_counts = close.notna().resample('1D').sum()
    daily_amount = amount.resample('1D').sum(min_count=24)
    daily_counts.to_csv(output/'observed-hour-count.csv')
    daily_amount.to_csv(output/'observed-daily-quote-volume.csv')
    save(output/'summary.json', dict(created_utc=datetime.now(timezone.utc).isoformat(),
        status='CONDITIONAL_UNIVERSE', surveyed_assets=len(qualification),
        statistics_assets=len(panel.bars),
        first_open=close.index.min().isoformat(), last_open=close.index.max().isoformat(),
        complete_24h_asset_days=int(daily_counts.eq(24).sum().sum()),
        fresh_oos=False, historical_rules_verified=False, historical_delisting_inventory_complete=False,
        qualification_scope='Data survey only; no factor outcomes or portfolio returns consumed',
        survivorship_scope='Named survey includes exit investigations; not a complete historical listing inventory'))
    print(json.dumps(dict(output=str(output), statistics_assets=len(panel.bars))), flush=True)


def freeze_contract(data, config, output):
    from factorlab.dataset.identity import file_hash
    from factorlab.research.cross_sectional_factors import definitions
    contract = json.loads(config.read_text(encoding='utf-8'))
    if contract['contract_state'] != 'PRE_TEST_DEFINITION_PENDING_FINAL_FREEZE':
        raise ValueError('expected an unscored pre-test definition')
    manifest = json.loads((data/'qualification_manifest.json').read_text(encoding='utf-8'))
    contract['factor_definitions'] = definitions()
    contract['input_identity'] = {
        str(path.relative_to(data)): file_hash(path)
        for symbol in manifest['symbols']
        for path in (data/symbol/'bars_1h.parquet', data/symbol/'funding.parquet')}
    contract['input_identity']['qualification_manifest.json'] = file_hash(data/'qualification_manifest.json')
    root = Path(__file__).resolve().parents[3]
    sources = ['src/factorlab/research/cross_sectional_data.py',
        'src/factorlab/research/cross_sectional_factors.py',
        'src/factorlab/research/cross_sectional_statistics.py',
        'src/factorlab/research/cross_sectional_study.py',
        'src/factorlab/factors/preprocess.py', 'src/factorlab/metrics/robustness.py']
    contract['source_identity'] = {name: file_hash(Path(str(files('factorlab').joinpath(
        name.removeprefix('src/factorlab/'))))) for name in sources}
    contract['input_identity'].update({f'{symbol}/current_rules.json': file_hash(data/symbol/'current_rules.json')
        for symbol in manifest['symbols'] if (data/symbol/'current_rules.json').is_file()})
    contract['data_root'] = str(data.resolve())
    contract['contract_state'] = 'FROZEN_PRE_TEST'
    contract['frozen_utc'] = datetime.now(timezone.utc).isoformat()
    output.mkdir(parents=True, exist_ok=False)
    save(output/'contract.json', contract)
    print(json.dumps(dict(output=str(output), frozen_utc=contract['frozen_utc'],
                          factor_definitions=len(contract['factor_definitions']))), flush=True)


def qualify_universe(data, contract, output):
    panel = load_public_panel(data)
    settings = contract['universe']
    allowed = eligibility(panel, **{key: settings[key] for key in (
        'min_history_hours', 'liquidity_hours', 'min_quote_volume',
        'completeness_fraction', 'max_assets')})
    decisions = allowed.loc[allowed.index.hour == contract['factor_processing']['decision_hour_utc']]
    start, end = map(pd.Timestamp, contract['historical_scope'].split('/'))
    decisions = decisions.loc[(decisions.index >= start) & (decisions.index < end)]
    output.mkdir(parents=True, exist_ok=False)
    decisions.to_parquet(output/'decision-time-eligibility.parquet')
    counts = decisions.sum(axis=1)
    counts.rename('eligible_assets').to_csv(output/'daily-asset-count.csv')
    decisions.sum().rename('eligible_dates').to_csv(output/'asset-coverage.csv')
    save(output/'summary.json', dict(status='CONDITIONAL_UNIVERSE',
        dates=len(decisions), minimum_assets=int(counts.min()), maximum_assets=int(counts.max()),
        median_assets=float(counts.median()),
        dates_meeting_minimum=int(counts.ge(settings['min_assets']).sum()),
        dates_below_minimum=int(counts.lt(settings['min_assets']).sum()),
        universe_rules=settings, current_status_used_as_historical_admission=False,
        historical_listing_and_exit_inventory_complete=False,
        factor_outcomes_consumed=False))
    print(json.dumps(dict(output=str(output), dates=len(decisions))), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=['qualify', 'universe', 'freeze', 'factors', 'economic-qualification', 'freeze-economic', 'economics'], required=True)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--config', type=Path)
    parser.add_argument('--factor-root', type=Path)
    parser.add_argument('--workers', type=int, default=1)
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    if args.stage == 'qualify':
        qualify(args.data, args.output)
    else:
        if args.config is None:
            parser.error('--config is required for this stage')
        if args.stage == 'freeze':
            freeze_contract(args.data, args.config, args.output)
            return
        contract = json.loads(args.config.read_text(encoding='utf-8'))
        if args.stage == 'universe':
            qualify_universe(args.data, contract, args.output)
        elif args.stage == 'economics':
            if args.factor_root is None:
                parser.error('--factor-root is required for economics')
            from factorlab.research.cross_sectional_economics import run_economic_validation
            run_economic_validation(load_public_panel(args.data), contract, args.factor_root, args.output,
                workers=args.workers, resume=args.resume, prepare_only=args.prepare_only)
        elif args.stage == 'freeze-economic':
            from factorlab.dataset.identity import file_hash
            from factorlab.research.cross_sectional_portfolios import candidate_registry
            from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
            _, _, rules, rows = prepare_execution_panel(load_public_panel(args.data),
                *contract['historical_scope'].split('/'))
            root = Path(__file__).resolve().parents[3]
            source_names = ['cross_sectional_portfolios.py', 'cross_sectional_combinations.py',
                            'cross_sectional_economic_data.py', 'multi_mechanism_execution.py']
            definition = dict(contract=contract, frozen_utc=datetime.now(timezone.utc).isoformat(),
                scope='CONDITIONAL_EXECUTION_SUBSET_NOT_WHOLE_UNIVERSE',
                eligible_symbols=[row['symbol'] for row in rows if row['status'] == 'CONDITIONAL_EXECUTABLE'],
                asset_qualification=rows, rules=rules, candidates=candidate_registry(contract),
                combinations=contract['portfolio']['multi_factor'],
                selection='VALIDATION_NET_NAV_WITH_EXPLICIT_DEFAULT_AND_RESIDUAL_REJECTION',
                economic_outcomes_consumed=False,
                source_identity={name: file_hash(root/'src/factorlab/research'/name) for name in source_names})
            args.output.mkdir(parents=True, exist_ok=False)
            save(args.output/'contract.json', definition)
            print(json.dumps(dict(output=str(args.output), assets=len(definition['eligible_symbols']),
                target_variants=len(definition['candidates']))), flush=True)
        elif args.stage == 'economic-qualification':
            from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
            _, _, rules, rows = prepare_execution_panel(load_public_panel(args.data),
                *contract['historical_scope'].split('/'))
            args.output.mkdir(parents=True, exist_ok=False)
            save(args.output/'assets.json', rows)
            save(args.output/'conditional-rules.json', rules)
            print(json.dumps(dict(output=str(args.output),
                statuses=pd.Series([row['status'] for row in rows]).value_counts().to_dict())), flush=True)
        else:
            from factorlab.research.cross_sectional_study import run_factor_study
            run_factor_study(load_public_panel(args.data), contract, args.output)


if __name__ == '__main__':
    main()
