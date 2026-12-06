"""Compare frozen and acquisition-time source decisions through the public signal runtime."""
import argparse
from copy import deepcopy
from dataclasses import asdict
from decimal import Decimal
import importlib.util
import json
from pathlib import Path
import sys
import zipfile

import pandas as pd


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def manifest(path):
    path = Path(path)
    if path.suffix == '.zip':
        with zipfile.ZipFile(path) as archive:
            return json.loads(archive.read('manifest.json'))
    return json.loads(path.read_text(encoding='utf-8-sig'))


def quantity_difference(original, candidate, mapping):
    """Compare economic symbols, retaining each manifest's official identity in outputs."""
    left = {mapping.get(symbol, symbol): Decimal(str(value)) for symbol, value in original.items()}
    right = {symbol: Decimal(str(value)) for symbol, value in candidate.items()}
    return {symbol: right.get(symbol, 0) - left.get(symbol, 0)
            for symbol in sorted(left.keys() | right.keys())}


def required_history_days(days, sessions, *, partial):
    """Allow declared leading history gaps, never gaps after the first observation."""
    expected = days[days >= sessions.min()] if partial else days
    if not expected.isin(sessions).all():
        raise ValueError('missing required warmup sessions')
    return expected


def compare(args):
    from factorlab.strategies.portfolio_signal_runtime import PortfolioSignalStrategy
    from factorlab.integrations.alpaca.strategy_data import _observation

    original, candidate = manifest(args.original_manifest), manifest(args.candidate_manifest)
    configs = [item['configuration']['configuration'] for item in (original, candidate)]
    left_cfg, right_cfg = configs
    if (left_cfg['input_columns'] != right_cfg['input_columns']
            or left_cfg['trade_symbols'] != right_cfg['trade_symbols']
            or left_cfg['history_limit'] != right_cfg['history_limit']
            or left_cfg['portfolio'] != right_cfg['portfolio']):
        raise ValueError('comparison requires identical research composition, pool and history limit')
    sys.path.insert(0, str(args.private_source.resolve()))
    entry = load_module('p17_differential_signal_entry', args.private_source / 'signal_entry.py').SleeveSignal
    envelopes = load_module('p17_differential_envelopes', args.envelope_builder)
    acquired = pd.read_json(args.bars, orient='table')
    acquired['session'] = pd.to_datetime(acquired.session).dt.tz_localize(None).dt.normalize()
    calendar = pd.read_csv(args.calendar, index_col=0)
    calendar.index = pd.to_datetime(calendar.index).tz_localize(None).normalize()
    signal, execution = pd.Timestamp(args.signal_session), pd.Timestamp(args.execution_session)
    if execution not in calendar.index or signal != calendar.index[calendar.index < execution][-1]:
        raise ValueError('signal must be the exchange session immediately before execution')
    days = calendar.index[calendar.index <= signal][-left_cfg['history_limit']:]
    if len(days) != left_cfg['history_limit']:
        raise ValueError('insufficient common calendar warmup')
    benchmark_artifact = json.loads(args.benchmark.read_text(encoding='utf-8'))
    actual_benchmark = {pd.Timestamp(row['payload']['session']): row
                        for row in benchmark_artifact['records']}
    frozen_benchmark = pd.read_parquet(args.frozen_market / 'benchmark.parquet').close
    if not days.isin(frozen_benchmark.index).all():
        raise ValueError('frozen benchmark does not cover identical requested warmup; select an overlap explicitly')
    frozen_bars = {symbol: pd.read_parquet(args.frozen_market / (symbol + '.parquet'))
                   for symbol in left_cfg['input_columns']}
    for symbol, frame in frozen_bars.items():
        required_history_days(days, frame.index,
            partial=symbol in left_cfg.get('partial_history_symbols', []))
    allocation = dict(cash=str(args.capital), positions={}, nav_adjustment='0', margin_call=False)
    initial_state = {} if args.state is None else json.loads(args.state.read_text(encoding='utf-8'))
    results = []
    for side, cfg in enumerate(configs):
        mapping = cfg['symbol_mapping']
        factors = {}
        if side == 0:
            driver = load_module('p17_differential_driver', args.replay_driver)
            execution_data = driver.ExecutionData.read(args.frozen_execution)
            for name in ('raw', 'adjusted'):
                frame = getattr(execution_data, name).reset_index()
                frame['symbol'] = frame.symbol.replace({'BRK.B': 'BRK-B'})
                setattr(execution_data, name, frame.set_index(['session', 'symbol']).sort_index())
            raw = execution_data.prices(signal, cfg['trade_symbols'], 'close')
            factors = {mapping[s]: str(Decimal(str(frozen_bars[s].at[signal, 'close'])) / raw[s])
                       for s in cfg['trade_symbols']}
        else:
            for symbol in cfg['trade_symbols']:
                rows = acquired.loc[(acquired.symbol == mapping[symbol]) & (acquired.session == signal)]
                last = rows.iloc[-1]
                factors[mapping[symbol]] = str(last.adjusted_close / last.raw_close)
        source = envelopes.FrozenSignalInputs(cfg, cfg, frozen_bars, frozen_benchmark.loc[days], 'FROZEN_DELIVERY')
        event = source.event(execution=execution, binding={}, allocation=deepcopy(allocation), factors=factors,
                             history_limit=len(days))
        # Use the evidenced exchange schedule, including early closes, for both sides.
        event['context']['calendar'] = [dict(date=str(day.date()),
            open=pd.Timestamp(calendar.loc[day, 'open']).tz_convert('America/New_York').strftime('%H:%M'),
            close=pd.Timestamp(calendar.loc[day, 'close']).tz_convert('America/New_York').strftime('%H:%M'))
            for day in [*days, execution]]
        if side:
            for research in cfg['input_columns']:
                official = mapping[research]
                frame = acquired.loc[(acquired.symbol == official) & acquired.session.isin(days)].sort_values('session')
                expected = required_history_days(days, pd.DatetimeIndex(frame.session),
                    partial=research in cfg.get('partial_history_symbols', []))
                if list(frame.session) != list(expected):
                    raise ValueError('actual source missing interior sessions: ' + official)
                rows = [_observation(row) for row in frame.to_dict('records')]
                for observation, row in zip(rows, frame.to_dict('records')):
                    observation['observed_at'] = max(pd.Timestamp(row['received_at']),
                        pd.Timestamp(row['adjusted_bar_received_at'])).to_pydatetime()
                group = event['symbols'] if research in cfg['trade_symbols'] else event['references']
                group[official] = dict(history={'closed_bar': rows})
            event['context']['benchmark'][cfg['benchmark_series']]['history'] = [actual_benchmark[day] for day in days]
        else:
            # Frozen delivery timestamps are research labels, not evidenced historical knowledge times.
            for group in (event['symbols'], event['references']):
                for envelope in group.values():
                    for row in envelope['history']['closed_bar']:
                        row['effective_at'] = pd.Timestamp(calendar.loc[pd.Timestamp(row['payload']['session']), 'close'])
        observed = [pd.Timestamp(row['observed_at']) for group in (event['symbols'], event['references'])
                    for envelope in group.values() for row in envelope['history']['closed_bar']]
        observed += [pd.Timestamp(row['observed_at']) for row in event['context']['benchmark'][cfg['benchmark_series']]['history']]
        event['event_time'] = max([pd.Timestamp.now(tz='UTC'), *observed]).to_pydatetime()
        strategy = PortfolioSignalStrategy(account_id='offline-differential', capital=str(args.capital),
            configuration=cfg, signal_module='signal_entry', signal_function='SleeveSignal')
        strategy._signal = lambda: entry
        decision = strategy.decide(event, deepcopy(initial_state))
        results.append(asdict(decision))
    aliases = {left_cfg['symbol_mapping'][symbol]: right_cfg['symbol_mapping'][symbol]
               for symbol in left_cfg['trade_symbols']}
    report = dict(kind='FROZEN_VS_ACQUIRED_DECISION_DIFFERENTIAL', admitted=False,
        historical_point_in_time=False, source_semantics='Acquisition-time non-PIT comparison; frozen timestamps are research labels.',
        account_basis='Identical flat cash account; identical initial checkpoint; no fills or production orders.',
        signal_session=str(signal.date()), execution_session=str(execution.date()),
        warmup_start=str(days[0].date()), history_sessions=len(days),
        original_package=original['package_id'], candidate_package=candidate['package_id'],
        frozen=results[0], acquired=results[1],
        target_weights_equal=(results[0]['state']['last_signal']['target_weights'] ==
                              results[1]['state']['last_signal']['target_weights']),
        research_orders_equal=(results[0]['state']['last_signal']['orders'] ==
                               results[1]['state']['last_signal']['orders']),
        public_quantity_delta=quantity_difference(results[0]['targets'], results[1]['targets'], aliases))
    args.output.write_text(json.dumps(report, indent=2, default=str) + '\n', encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('original-manifest', 'candidate-manifest', 'private-source', 'envelope-builder',
                 'frozen-market', 'bars', 'benchmark', 'calendar', 'frozen-execution', 'replay-driver', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--state', type=Path)
    parser.add_argument('--signal-session', required=True)
    parser.add_argument('--execution-session', required=True)
    parser.add_argument('--capital', type=int, default=300000)
    compare(parser.parse_args())


if __name__ == '__main__':
    main()
