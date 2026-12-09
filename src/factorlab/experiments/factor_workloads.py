"""Registered cross-sectional studies use the existing frozen factor protocol."""
from datetime import datetime, timezone
from importlib.resources import files
import json

import pandas as pd
from pathlib import Path

from factorlab.dataset.identity import file_hash
from factorlab.experiments.research_tasks import panel_input_root, relative_path
from factorlab.research.cross_sectional_data import load_public_panel, eligibility
from factorlab.research.cross_sectional_study import run_factor_study


def run_factor_research(parameters, inputs, output):
    """Execute a declared stage without constructing another factor engine."""
    data = panel_input_root(inputs)
    stage = parameters.get('stage', 'factors')
    output = Path(output) / 'study'
    if stage == 'qualify':
        qualify(data, output)
        return json.loads((output / 'summary.json').read_text(encoding='utf-8'))
    definition_path = Path(inputs['definition'])
    if stage == 'freeze':
        freeze_contract(data, definition_path, output)
        return json.loads((output / 'contract.json').read_text(encoding='utf-8'))
    contract = json.loads(definition_path.read_text(encoding='utf-8'))
    declared = {Path(value).resolve() for value in inputs.values()}
    for name, identity in contract['input_identity'].items():
        path = data / relative_path(name)
        if path.resolve() not in declared or file_hash(path) != identity:
            raise ValueError('Frozen factor input differs from declared data: ' + name)
    if stage == 'universe':
        qualify_universe(data, contract, output)
        return json.loads((output / 'summary.json').read_text(encoding='utf-8'))
    if stage != 'factors':
        raise ValueError('Unregistered factor research stage')
    summary = run_factor_study(load_public_panel(data), contract, output)
    return dict(entry='factor_research', stage=stage, status='COMPLETED',
                comparisons=len(summary), family_size=int(len(contract['factor_definitions']) *
                len(contract['factor_processing']['transforms']) *
                len(contract['factor_processing']['horizon_days']) * 3),
                historical_research_is_fresh_oos=False,
                evidence='study/summary.csv', output_level='summary')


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
