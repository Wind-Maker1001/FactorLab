"""Prepare portable frozen traded-Grid inputs without executing research accounts."""
import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile

import pandas as pd

from factorlab.research.data_versions import DataVersionStore
from factorlab.strategies.grid import GridConfig


BAR_FIELDS = ('open_time', 'close_time', 'open', 'high', 'low', 'close', 'volume',
              'quote_volume', 'trade_count', 'taker_buy_volume', 'taker_buy_quote_volume')


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def collector_bars(bars, protocol):
    """Preserve certified observed fields; require the exact closed hourly calendar."""
    missing = set(BAR_FIELDS) - set(bars.columns)
    if missing:
        raise ValueError('Certified bars lack observed collector fields: ' + ', '.join(sorted(missing)))
    times = pd.DatetimeIndex(pd.to_datetime(bars.open_time, utc=True))
    expected = pd.date_range(*protocol['window'], freq='h', inclusive='left')
    if not times.equals(expected):
        raise ValueError('Certified bars differ from the frozen hourly calendar')
    closes = pd.DatetimeIndex(pd.to_datetime(bars.close_time, utc=True))
    if not closes.equals(times + pd.Timedelta(hours=1) - pd.Timedelta(milliseconds=1)):
        raise ValueError('Certified bar close times are not closed hourly source buckets')
    for field in BAR_FIELDS[2:]:
        values = pd.to_numeric(bars[field], errors='raise')
        if values.isna().any():
            raise ValueError('Certified observed field has missing values: ' + field)
    return bars.loc[:, BAR_FIELDS].copy()


def executable_spec(protocol, template, version):
    """Translate the frozen numerical design to the existing P19-06 contract."""
    spec = json.loads(json.dumps(template))
    inference = protocol['inference']
    execution = protocol['execution']
    config = GridConfig(**protocol['original_grid'], fee_bps=execution['fee_bps'],
                        slippage_bps=execution['slippage_bps'])
    spec.update(study_id=protocol['study_id'], qualification=protocol['qualification'],
        data_version=version, symbols=[protocol['symbol']], grid_symbol=protocol['symbol'],
        regime_asset=protocol['symbol'], engines=['grid'], regime=protocol['regime'],
        minimum_state_observations=protocol['state_rules']['minimum_validation_state_observations'],
        grid_entry_factors=protocol['candidate_entry_factors'], signal_candidates=[],
        high_volatility_risk_multipliers=protocol['candidate_high_volatility_risk_multipliers'],
        low_volatility_risk_multiplier=protocol['low_volatility_risk_multiplier'],
        arms=list(protocol['arms']),
        folds=[dict(id='f1', **{key: protocol[key] for key in ('train', 'validation', 'test')})],
        primary=dict(contrast='D-A', statistic='mean_paired_daily_net_return',
                     alternative=inference['alternative'], alpha=inference['alpha'],
                     holm_family=inference['primary_family']),
        secondary_contrasts=inference['secondary_family'],
        inference=dict(confidence_level=inference['confidence_level'], hac_lags=inference['hac_lags'],
            bootstrap_block_days=inference['moving_block_days'],
            bootstrap_repetitions=inference['bootstrap_repetitions'],
            min_valid_days=inference['minimum_daily_observations'], min_coverage=1.0,
            holding_days=1, random_seed=inference['seed']),
        stationary_mean_block_length=float(inference['stationary_mean_block_days']),
        overfitting=dict(partitions=inference['validation_overfitting']['partitions'],
            benchmark_annual_sharpe=inference['validation_overfitting']['benchmark_annual_sharpe'],
            actual_search_scope=inference['validation_overfitting']['scope']),
        no_test_rescue=protocol['no_test_rescue'], production_execution=protocol['production_execution'])
    spec['execution'].update(capital=execution['capital'], fee_rate=execution['fee_bps']/10000,
        slippage_bps=execution['slippage_bps'], participation=execution['participation'],
        terminal_liquidation=execution['terminal_liquidation'], funding=False)
    spec['grid'] = dict(config=asdict(config), rules=protocol['rules'], funding=False,
        geometry=execution['geometry'], budget_breach='EXISTING_FULL_POSITION_EXIT_NO_AUTO_RESTART')
    spec['source_provenance'] = dict(source=protocol['source'], window=protocol['window'],
        qualification=protocol['qualification'], state_rules=protocol['state_rules'],
        execution=execution, selection=protocol['selection'], inference=inference,
        funding_overlay=protocol['funding_overlay'])
    return spec


def prepare(snapshot, protocol, template, output, commit):
    if not isinstance(commit, str) or not re.fullmatch('[a-f0-9]{40}', commit):
        raise ValueError('A full pinned Git commit is required')
    snapshot, protocol, template, output = map(Path, (snapshot, protocol, template, output))
    frozen = json.loads(protocol.read_text(encoding='utf-8'))
    # Reuse the source-generation, byte-identity and split admission contract.
    from tools.research.prepare_traded_grid_inputs import prepare as admit
    with tempfile.TemporaryDirectory(prefix='traded-grid-admission-') as temporary:
        admission = admit(snapshot, protocol, Path(temporary) / 'admission.json')
    bars = collector_bars(pd.read_parquet(snapshot / 'bars.parquet'), frozen)
    source_manifest = json.loads((snapshot / 'manifest.json').read_text(encoding='utf-8'))
    output.mkdir(parents=True, exist_ok=False)
    normalized = output / 'collector'
    symbol_dir = normalized / frozen['symbol']
    symbol_dir.mkdir(parents=True)
    bars.to_parquet(symbol_dir / 'bars_1h.parquet', index=False)
    pd.DataFrame({'funding_time': pd.Series(dtype='datetime64[ns, UTC]'),
                  'funding_rate': pd.Series(dtype=float), 'mark_price': pd.Series(dtype=float)}).to_parquet(
                      symbol_dir / 'funding.parquet', index=False)
    write_json(symbol_dir / 'current_rules.json', source_manifest['contract']['exchange_info'])
    write_json(normalized / 'qualification_manifest.json', dict(schema_version=1,
        requested_start_utc=frozen['window'][0], qualification=frozen['qualification'],
        source=frozen['source'], funding='EMPTY_UNFUNDED_PRIMARY_NOT_OBSERVED_ZERO_RATES',
        symbols={frozen['symbol']: dict(errors=[], end_exclusive_utc=frozen['window'][1])}))
    version = DataVersionStore(output / 'data').update(normalized)
    spec = executable_spec(frozen, json.loads(template.read_text(encoding='utf-8')), version['version_id'])
    spec['source_provenance'].update(protocol_sha256=sha256(protocol.read_bytes()).hexdigest(),
        source_admission=admission,
        collector_mapping={field: field for field in BAR_FIELDS},
        funding='EMPTY_PRIMARY_UNFUNDED;NOT_A_HISTORICAL_FUNDING_DATASET')
    write_json(output / 'definition.json', spec)
    inputs = dict(definition='definition.json', data='data/versions/' + version['version_id'] + '.json')
    for index, part in enumerate(version['partitions'].values()):
        inputs['data_' + str(index)] = 'data/' + part['path']
    manifest = dict(schema_version=1, commit=commit, timeout_seconds=86400, budget_cu=0,
        tasks=[dict(id='traded-grid', entry='regime_optimization',
            parameters=dict(workers=2, output_level='audit'), inputs=inputs, device='cpu',
            memory_budget_mb=2048, gpu_memory_limit_mb=None, timeout_seconds=86400,
            outputs=['report.json', 'study/summary.json', 'study/selection-lock.json',
                     'study/inference.json', 'study/grid/test/A/daily.csv',
                     'study/grid/test/D/daily.csv'])])
    write_json(output / 'manifest.json', manifest)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('snapshot', 'protocol', 'template', 'output'):
        parser.add_argument('--' + name, required=True, type=Path)
    parser.add_argument('--commit', required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.snapshot, args.protocol, args.template, args.output, args.commit), indent=2))


if __name__ == '__main__':
    main()
