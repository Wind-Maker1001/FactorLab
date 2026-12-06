"""Build a trusted external release and data-only Runner inputs."""
import argparse
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from factorlab.strategies.package import build_package, install_package
from factorlab.strategies.protocol import V2
from examples.strategy_package_research.strategy import MovingAverageReference


def prepare(output, *, commit, market='us_equity', output_level='standard',
            capital='100000', fee_bps=2.0, lookback=3, runtime_profile=None):
    if market not in {'us_equity', 'china_ashare'}:
        raise ValueError('unsupported market')
    if output_level not in {'summary', 'standard', 'full'}:
        raise ValueError('unsupported output level')
    if not 0 <= fee_bps < 10000:
        raise ValueError('fee_bps must be in [0, 10000)')
    if type(lookback) is not int or not 2 <= lookback < 31:
        raise ValueError('synthetic fixture requires lookback in [2, 30]')
    china = market == 'china_ashare'
    symbols = ['600000', '600001'] if china else ['IBM', 'ORCL']
    strategy = MovingAverageReference('CHINA_ASHARE' if china else 'ALPACA_US_EQUITY',
                                      symbols, capital, lookback)
    spec = asdict(strategy.describe())
    requirements = {key: spec[key] for key in ('data', 'schedule', 'state', 'capital', 'execution')}
    requirements['capital']['requested'] = str(requirements['capital']['requested'])
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    manifest = dict(schema_version=2, interface=V2,
        strategy_id=spec['strategy_id'], strategy_version=spec['version'], market=spec['market'],
        account_id=spec['account_id'], symbols=symbols, execution_mode=spec['decision_kind'],
        requirements=requirements, code_commit=commit, entrypoint='strategy:MovingAverageReference',
        configuration=dict(market=spec['market'], symbols=symbols, capital=capital, lookback=lookback),
        evidence={'source_kind': 'SYNTHETIC', 'purpose': 'external package compatibility example'},
        migration='wait_flat', dependencies=[], files={'strategy.py': ''})
    if runtime_profile is not None:
        manifest['runtime_profile'] = runtime_profile
    package = build_package(Path(__file__).parent, manifest, output / 'strategy.zip')
    install_package(output / 'strategy.zip', output / 'releases')
    tz = ZoneInfo('Asia/Shanghai' if china else 'America/New_York')
    first = datetime(2024, 1, 8)
    dates = [first + timedelta(days=i) for i in range(47) if (first + timedelta(days=i)).weekday() < 5]
    def stamp(day, hour, minute=0):
        return day.replace(hour=hour, minute=minute, tzinfo=tz).astimezone(timezone.utc).isoformat()
    sessions = [dict(date=day.date().isoformat(), open=stamp(day, 9, 30),
                     close=stamp(day, 15 if china else 16)) for day in dates]
    end_index = len(dates) - 4
    ids = list(symbols)
    bars, references = [], []
    for i, day in enumerate(dates[:end_index + 1]):
        date = day.date().isoformat()
        for j, iid in enumerate(ids):
            close = round(30 + j * 10 + (i % 10 if (i // 10) % 2 == 0 else 10 - i % 10) * .2, 4)
            opening = round(close - .05, 4)
            row = dict(date=date, instrument_id=iid, raw_open=opening, raw_high=close + .1,
                       raw_low=opening - .1, raw_close=close, volume=1000000 + i * 100,
                       halted=False)
            if china:
                row.update(limit_up=round(close * 1.1, 2), limit_down=round(close * .9, 2),
                           no_price_limit=False)
            bars.append(row)
        references.append(dict(observed_at=sessions[i]['close'], effective_at=sessions[i]['close'],
                               source='synthetic-regime-v1', payload={'risk_on': i % 12 < 9,
                                   'provenance': 'SYNTHETIC_REGIME_V1', 'known_at': sessions[i]['close']}))
    securities = [dict(instrument_id=iid, symbol=symbol, market='CN' if china else 'US',
        exchange='XSHG' if china else 'XNYS', asset_class='equity', currency='CNY' if china else 'USD',
        security_type='common_stock', listing_date='2010-01-04', delisting_date=None,
        valid_from='2010-01-04', valid_to=None, available_at='2010-01-01T00:00:00+00:00',
        source_identity='SYNTHETIC:' + symbol, evidence='SYNTHETIC_IDENTITY',
        **({'board': 'main'} if china else {})) for iid, symbol in zip(ids, symbols)]
    definition = dict(schema_version=1, package_id=package['package_id'], market=market,
        symbols=symbols, window=dict(start=stamp(dates[lookback], 0), end=stamp(dates[end_index], 23, 59),
                                    warmup_start=stamp(dates[0], 0)),
        account=dict(initial_cash=float(capital), currency='CNY' if china else 'USD'),
        execution=dict(schedule='previous_close_next_open', gross_cap=.8),
        evaluation=dict(benchmark='benchmark', periods_per_year=252, risk_free_rate=0.0),
        data=dict(source_kind='SYNTHETIC', source_id='external-ma-fixture', data_version='1'),
        output_level=output_level)
    values = dict(definition=definition, bars=bars,
        calendar=dict(market='CN' if china else 'US', timezone=str(tz),
                      version='SYNTHETIC_SESSIONS_V1', sessions=sessions),
        securities=securities,
        fees=dict(version='SYNTHETIC_FEES_V1', periods=[dict(start=dates[0].date().isoformat(),
            end=dates[-1].date().isoformat(), commission_per_share=0., minimum=0.,
            buy_bps=fee_bps, sell_bps=fee_bps, sell_per_share=0., sell_maximum=0.)]),
        actions=dict(version='SYNTHETIC_NO_ACTIONS_V1', coverage_start=dates[0].date().isoformat(),
                     coverage_end=dates[-1].date().isoformat(), instrument_ids=ids, events=[]),
        benchmark=[dict(date=day.date().isoformat(), benchmark_nav=1 + i * .001)
                   for i, day in enumerate(dates[:end_index + 1])],
        reference_observations={'SYNTHETIC_REGIME': {'feature': references}})
    for name, value in values.items():
        (output / (name + '.json')).write_text(json.dumps(value, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    runner = dict(schema_version=1, commit=commit, timeout_seconds=3600, budget_cu=0, tasks=[dict(
        id='external_' + market, entry='strategy_package_replay', parameters={},
        inputs={name: name + '.json' for name in values}, device='cpu', memory_budget_mb=1024,
        gpu_memory_limit_mb=None, timeout_seconds=1800, outputs=['definition.json', 'study.json'])])
    path = output / 'manifest.json'
    path.write_text(json.dumps(runner, indent=2) + '\n', encoding='utf-8')
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    command = commands.add_parser('prepare')
    command.add_argument('output', type=Path)
    command.add_argument('--commit', required=True)
    command.add_argument('--market', choices=['us_equity', 'china_ashare'], default='us_equity')
    command.add_argument('--output-level', choices=['summary', 'standard', 'full'], default='standard')
    command.add_argument('--capital', default='100000')
    command.add_argument('--fee-bps', type=float, default=2.)
    command.add_argument('--lookback', type=int, default=3)
    command.add_argument('--runtime-profile', choices=['lightweight'])
    args = vars(parser.parse_args())
    args.pop('command')
    print(prepare(**args))


if __name__ == '__main__':
    main()
