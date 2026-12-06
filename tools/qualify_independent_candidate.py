"""Derive independent source-change candidates and acquire read-only qualification data."""
import argparse
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote


BRK_ID = '71bb19d0-6c5f-4881-9552-33224badd810'


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, default=str) + '\n', encoding='utf-8')


def verify_identity(evidence, columns):
    assets = evidence['assets']
    for symbol in columns:
        row = assets[symbol]
        expected = 'BRK.B' if symbol == 'BRK-B' else symbol
        asset = row['asset']
        if (row['official_symbol'] != expected or asset['symbol'] != expected
                or asset['class'] != 'us_equity' or not asset['id']):
            raise ValueError('official identity mismatch: ' + symbol)
    brk = assets['BRK-B']['asset']
    if (brk['id'] != BRK_ID or brk['exchange'] != 'NYSE'
            or brk['name'] != 'BERKSHIRE HATHAWAY Class B'):
        raise ValueError('Berkshire Class B identity mismatch')


def derive(plan_path, identity_path, output):
    from factorlab.integrations.alpaca.benchmark_data import BENCHMARK_SERIES

    original = read_json(plan_path)
    identity = read_json(identity_path)
    if not isinstance(original, list) or not original:
        raise ValueError('expected composed signal-package recipe array')
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    candidates = deepcopy(original)
    for index, recipe in enumerate(candidates):
        cfg = recipe['configuration']
        verify_identity(identity, cfg['input_columns'])
        before = {key: deepcopy(cfg.get(key)) for key in
                  ('symbol_mapping', 'reference_source', 'benchmark_series', 'feed')}
        cfg['symbol_mapping']['BRK-B'] = 'BRK.B'
        cfg['reference_source'] = 'ALPACA:iex'
        cfg['feed'] = 'iex'
        cfg['benchmark_series'] = BENCHMARK_SERIES
        cfg['version'] += '-independent-iex'
        recipe['runtime'] = 'portfolio'
        recipe['private_source'] = str((Path(plan_path).resolve().parent / recipe['private_source']).resolve())
        recipe['destination'] = str(output / f'candidate-{index}.zip')
        recipe['evidence'] = dict(recipe['evidence'], independent_candidate={
            'admitted': False, 'equivalence_claimed': False,
            'original_plan': str(Path(plan_path).resolve()),
            'original_source_declarations': before,
            'source_semantics': 'Newly acquired Alpaca IEX raw bars with Yahoo ratio adjustments; '
                                'Yahoo ^SP500TR total-return close; not frozen delivery or historical PIT.',
            'identity': identity,
            'execution_status': 'Unchanged placeholder account and short/fractional declarations; not admission evidence.'})
    path = output / 'candidate-plan.json'
    write_json(path, candidates)
    return path


def acquire(plan_path, credential_file, cutoff, output):
    import pandas as pd
    from factorlab.integrations.alpaca.http import AlpacaConfig, PaperHTTP
    from factorlab.integrations.alpaca.market_data.cache import MarketCache
    from factorlab.integrations.alpaca.market_data.client import Credentials, MarketDataClient
    from factorlab.integrations.alpaca.market_data.service import MarketDataService
    from factorlab.integrations.alpaca.strategy_assets import StrategyAssets
    from factorlab.integrations.alpaca.strategy_data import StrategyData
    from factorlab.integrations.alpaca.benchmark_data import YahooSP500TRProvider
    from factorlab.strategies.portfolio_signal_runtime import PortfolioSignalStrategy

    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    receipt = dict(purpose='READ_ONLY_SOURCE_QUALIFICATION', admitted=False,
                   historical_point_in_time=False, equivalence_claimed=False,
                   started_at=datetime.now(timezone.utc).isoformat(), candidates=[])
    clock = lambda: datetime.now(timezone.utc)
    config = AlpacaConfig.from_file(credential_file)
    http = PaperHTTP(config)
    client = MarketDataClient(Credentials(config.key_id, config.secret_key), feed='iex', attempts=1)
    assets = StrategyAssets(SimpleNamespace(read_asset=lambda symbol: http.request(
        'GET', '/v2/assets/' + quote(symbol, safe=''))), None, clock=clock)
    benchmark_provider = YahooSP500TRProvider(clock=clock)
    transport = benchmark_provider.transport
    benchmark_responses = []
    def capture_benchmark(url, timeout):
        status, payload = transport(url, timeout)
        benchmark_responses.append(dict(url=url, status=status, acquired_at=clock(), payload=payload))
        write_json(output / 'yahoo-sp500tr-responses.json', benchmark_responses)
        return status, payload
    benchmark_provider.transport = capture_benchmark
    data = StrategyData(assets, clock=clock, benchmark_provider=benchmark_provider)
    try:
        recipes = read_json(plan_path)
        start = str((pd.Timestamp(cutoff) - pd.Timedelta(days=max(
            recipe['configuration']['history_limit'] for recipe in recipes) * 2 + 30)).date())
        calendar_end = str((pd.Timestamp(cutoff) + pd.Timedelta(days=7)).date())
        service = MarketDataService.connect(client, MarketCache(output / 'cache'), start=start, end=calendar_end)
        service.calendar.schedule.to_csv(output / 'calendar.csv')
        close = service.calendar.schedule.loc[pd.Timestamp(cutoff), 'close']
        for index, recipe in enumerate(recipes):
            cfg = recipe['configuration']
            spec = PortfolioSignalStrategy(account_id=recipe['account_id'], capital=recipe['capital'],
                configuration=cfg, signal_module=recipe['signal_module'],
                signal_function=recipe.get('signal_function', 'calculate_signal')).describe()
            data.qualify(service, spec)
            identity = recipe['evidence']['independent_candidate']['identity']
            verify_identity(identity, cfg['input_columns'])
            resolved = {}
            instruments = []
            for research_symbol in cfg['input_columns']:
                symbol = cfg['symbol_mapping'][research_symbol]
                instrument = assets.reference_instrument(symbol)
                if instrument.instrument_id != identity['assets'][research_symbol]['asset']['id']:
                    raise ValueError('live official identity changed: ' + symbol)
                instruments.append(instrument)
                resolved[symbol] = instrument.instrument_id
            days = service.calendar.schedule.loc[:pd.Timestamp(cutoff)].index[-cfg['history_limit']:]
            if len(days) != cfg['history_limit']:
                raise ValueError('insufficient calendar history')
            history = service.prepare_history(instruments, start=days[0], end=days[-1],
                                              adjustment='all', adjustment_basis='yahoo_ratio')
            history.bars.to_json(output / f'candidate-{index}-bars.json', orient='table', date_format='iso')
            # Qualification uses the same completeness and partial-listing boundary as runtime.
            window = SimpleNamespace(signal_cutoff=close)
            data._adjusted_daily_frames(service, instruments, days, window=window,
                adjustment_basis='yahoo_ratio', partial_symbols=set(spec.data.get('allow_partial_symbol_history', ())))
            references = data._references(service, spec, window)
            write_json(output / f'candidate-{index}-references.json', references)
            benchmark = data.benchmark_provider.history(cfg['benchmark_series'], calendar=service.calendar,
                                                       days=days, signal_cutoff=close)
            write_json(output / f'candidate-{index}-benchmark.json', asdict(benchmark))
            receipt['candidates'].append(dict(index=index, assets=resolved, qualified=True,
                rows=len(history.bars), prepared_at=history.prepared_at,
                raw_adjusted_differences={symbol: dict(
                    rows=len(frame),
                    changed_close_rows=int((frame.raw_close != frame.adjusted_close).sum()),
                    missing_adjusted_close=int(frame.adjusted_close.isna().sum()))
                    for symbol, frame in history.bars.groupby('symbol')},
                source_changes=recipe['evidence']['independent_candidate']))
        receipt['status'] = 'SOURCE_QUALIFIED_NOT_ADMITTED'
    except Exception as error:
        receipt.update(status='FAILED', error_type=type(error).__name__, error=str(error))
        raise
    finally:
        receipt['completed_at'] = clock().isoformat()
        receipt['history_http_evidence'] = client.evidence
        write_json(output / 'receipt.json', receipt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    derive_parser = commands.add_parser('derive')
    derive_parser.add_argument('--plan', required=True)
    derive_parser.add_argument('--identity', required=True)
    derive_parser.add_argument('--output', required=True)
    derive_parser.add_argument('--build', action='store_true')
    acquire_parser = commands.add_parser('acquire')
    acquire_parser.add_argument('--plan', required=True)
    acquire_parser.add_argument('--credential-file', required=True)
    acquire_parser.add_argument('--cutoff', required=True, help='Completed exchange session YYYY-MM-DD')
    acquire_parser.add_argument('--output', required=True)
    args = parser.parse_args()
    if args.command == 'derive':
        path = derive(args.plan, args.identity, args.output)
        if args.build:
            from factorlab.strategies.signal_package import build_signal_plan
            print(json.dumps(build_signal_plan(path), indent=2))
        else:
            print(path)
    else:
        acquire(args.plan, args.credential_file, args.cutoff, args.output)


if __name__ == '__main__':
    main()
