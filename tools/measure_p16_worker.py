"""Offline isolated-Worker/checkpoint workload over captured official bars (Linux)."""
import argparse
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import resource
import sqlite3
from time import monotonic, process_time

from factorlab.strategies.loader import LoadedStrategy
from factorlab.strategies.protocol import V2
from factorlab.trading.storage import decode, dumps


SOURCE = '''from decimal import Decimal
from factorlab.strategies.protocol import StrategySpecV2, DecisionV2
class Window:
    def __init__(self, symbols):
        self.symbols = symbols
    def describe(self):
        return StrategySpecV2(strategy_id='window_measurement', version='1',
            market='BINANCE_USDM', account_id='offline', symbols=self.symbols,
            decision_kind='target_weights',
            data=dict(data_types=['closed_bar'], history_limit=1,
                      historical_observations=True, warmup_bars=1440, warmup_batch_bars=24),
            schedule=dict(kind='interval', interval_seconds=3600),
            state=dict(version='1', migration='preserve', from_versions=[]),
            capital=dict(currency='USDT', requested=Decimal(1)),
            execution=dict(order_types=['MARKET'], time_in_force=['GTC'], shorting=False,
                           fractional_quantities=True, reduce_only=False))
    def decide(self, event, state):
        bars = dict(state.get('bars', {}))
        for symbol, context in event['symbols'].items():
            rows = list(bars.get(symbol, []))
            for observation in context['history']['closed_bar']:
                bar = observation['payload']
                rows.append([bar['opened_at'].isoformat(), str(bar['close']),
                             str(bar['quote_volume'])])
            bars[symbol] = rows[-1440:]
        return DecisionV2('target_weights', state={'bars': bars})
'''


def measure(database, output, *, resume_checkpoint=None, replay_rounds=1):
    output.mkdir(parents=True, exist_ok=False)
    source = output / 'window.py'
    source.write_text(SOURCE, encoding='utf-8')
    db = sqlite3.connect(f'file:{database.resolve().as_posix()}?mode=ro', uri=True)
    symbols = [row[0] for row in db.execute('SELECT DISTINCT symbol FROM bars ORDER BY symbol')]
    if len(symbols) != 30:
        raise ValueError('30 captured symbols required')
    first, last = db.execute('SELECT min(closed_at),max(closed_at) FROM bars').fetchone()
    boundary = datetime.fromisoformat(last)
    cursor = datetime.fromisoformat(first) - timedelta(hours=1)
    checkpoint = sqlite3.connect(output / 'checkpoint.sqlite3')
    checkpoint.execute('CREATE TABLE state (id INTEGER PRIMARY KEY,payload TEXT)')
    binding = dict(market='BINANCE_USDM', account_id='offline', instance_id='measurement',
                   allocation_id='offline', strategy_id='window_measurement')
    strategy = LoadedStrategy(source, trusted=True, class_name='Window', version='1',
                              parameters={'symbols': symbols}, timeout=60)
    state, events, receipts = {}, 0, []
    round_samples = []
    if resume_checkpoint is not None:
        previous = sqlite3.connect(f'file:{resume_checkpoint.resolve().as_posix()}?mode=ro', uri=True)
        state = decode(json.loads(previous.execute('SELECT payload FROM state WHERE id=1').fetchone()[0]))
        previous.close()
        # Hold out the last captured hour; restore it as a single real-data increment.
        state = {'bars': {symbol: state['bars'][symbol][:-1] for symbol in symbols}}
        cursor = boundary - timedelta(hours=1)
    started, cpu = monotonic(), process_time()
    summary = dict(scope='offline 30-symbol bounded-window Worker IPC and SQLite checkpoint; '
                        'not Funding Carry computation, account execution or live incremental acquisition',
                   symbols=symbols, network_requests=0, warmup_bars=1440,
                   batch_bars=1 if resume_checkpoint else 24,
                   mode='held-out final-hour incremental replay' if resume_checkpoint else 'cold Worker warmup',
                   replay_rounds=replay_rounds)
    try:
        while cursor < boundary:
            end = min(boundary, cursor + timedelta(hours=24))
            contexts = {}
            for symbol in symbols:
                bars = [decode(json.loads(row[0])) for row in db.execute(
                    'SELECT payload FROM bars WHERE symbol=? AND closed_at>? AND closed_at<=? '
                    'ORDER BY closed_at', (symbol, cursor.isoformat(), end.isoformat()))]
                if len(bars) != (end - cursor) // timedelta(hours=1):
                    raise ValueError(f'{symbol}: incomplete captured batch')
                observations = [dict(effective_at=bar['closed_at'], observed_at=bar['available_at'],
                                     source=bar['source'], payload=bar) for bar in bars]
                contexts[symbol] = dict(watermark=end.isoformat(), history={'closed_bar': observations},
                                       observations={'closed_bar': observations[-1]})
            now = max(value['observations']['closed_bar']['observed_at'] for value in contexts.values())
            event = dict(protocol=V2, binding=binding, event_id=f'batch:{events}', event_time=now,
                         historical=resume_checkpoint is None, data_type='closed_bar', symbols=contexts,
                         account={}, allocation={'currency': 'USDT', 'amount': 1})
            result = strategy.decide(event, state)
            if result.targets or result.orders or result.cancellations:
                raise ValueError('measurement Worker proposed execution')
            payload = dumps(result.state)
            with checkpoint:
                checkpoint.execute('INSERT OR REPLACE INTO state VALUES(1,?)', (payload,))
            state = decode(json.loads(checkpoint.execute('SELECT payload FROM state WHERE id=1').fetchone()[0]))
            receipts.append(strategy.last_worker_receipt)
            events += 1
            cursor = end
            if resume_checkpoint is not None:
                resident_pages = int(Path('/proc/self/statm').read_text().split()[1])
                round_samples.append(dict(round=events, elapsed_seconds=monotonic()-started,
                    parent_resident_bytes=resident_pages * os.sysconf('SC_PAGE_SIZE'),
                    checkpoint_bytes=len(payload.encode())))
                if events < replay_rounds:
                    # Each round replays the same held-out bar, not invented future market data.
                    state = {'bars': {symbol: state['bars'][symbol][:-1] for symbol in symbols}}
                    cursor = boundary - timedelta(hours=1)
        if any(len(state['bars'][symbol]) != 1440 for symbol in symbols):
            raise ValueError('incomplete Worker checkpoint')
        summary.update(status='complete', batches=events, checkpoint_bytes=len(payload.encode()),
                       checkpoint_rows=sum(map(len, state['bars'].values())))
    except Exception as error:
        summary.update(status='failed', error_type=type(error).__name__, error=str(error))
        raise
    finally:
        strategy.close()
        db.close()
        checkpoint.close()
        summary.update(round_samples=round_samples,
                       elapsed_seconds=monotonic()-started, parent_cpu_seconds=process_time()-cpu,
                       parent_peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                       child_peak_rss_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
                       child_cpu_seconds=resource.getrusage(resource.RUSAGE_CHILDREN).ru_utime
                                         + resource.getrusage(resource.RUSAGE_CHILDREN).ru_stime)
        (output / 'measurement.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
        (output / 'worker-receipts.json').write_text(json.dumps(receipts, default=str), encoding='utf-8')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--resume-checkpoint', type=Path)
    parser.add_argument('--replay-rounds', type=int, default=1)
    args = parser.parse_args()
    if args.replay_rounds < 1 or (args.replay_rounds != 1 and args.resume_checkpoint is None):
        parser.error('positive replay rounds require a resume checkpoint')
    measure(args.database, args.output, resume_checkpoint=args.resume_checkpoint,
            replay_rounds=args.replay_rounds)
