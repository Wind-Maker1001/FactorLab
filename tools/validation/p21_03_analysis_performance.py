"""Measure disk-backed TCA reporting on a declared synthetic order count."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path
import tempfile
import time

from factorlab._process_memory import peak_memory_bytes
from factorlab.research.execution_tca import Benchmark, Context, Observation, analyze_order, write_report
from factorlab.research.execution_tca.report import dumps
from factorlab.trading.contracts import Market, OrderEvent, OrderIntent, OrderStatus, OrderType, Side


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--orders', required=True, type=int)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if args.orders <= 0:
        parser.error('positive order count required')
    at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    context = Context('synthetic-performance', 'bounded-report', None, 'USDT', 'SYNTHETIC', 'declared-generator',
                      decision_at=at, decision=Benchmark(D(100), at, 'synthetic'), fill_history_complete=True)
    started = time.perf_counter()
    baseline = peak_memory_bytes()

    def rows():
        for i in range(args.orders):
            identity = f'performance-{i}'
            intent = OrderIntent(Market.BINANCE_SPOT, 'BTCUSDT', Side.BUY, OrderType.MARKET, D(1), None, identity)
            event = OrderEvent(identity, identity, OrderStatus.FILLED, D(1), D(100) + D(i % 100) / 100,
                               at, 'synthetic', identity, D('.1'))
            yield analyze_order(intent, [Observation(event)], context)
    with tempfile.TemporaryDirectory(prefix='factorlab-tca-performance-') as directory:
        output = Path(directory) / 'report'
        summary = write_report(rows(), output)
        result = dict(**summary, evidence_class='SYNTHETIC', elapsed_seconds=time.perf_counter() - started,
                      baseline_process_peak_bytes=baseline, process_peak_bytes=peak_memory_bytes(),
                      output_bytes=sum(path.stat().st_size for path in output.iterdir()),
                      measurement_scope='research reporting process, lifetime OS peak; not execution telemetry')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(dumps(result) + '\n', encoding='utf-8')
    print(dumps(result))


if __name__ == '__main__':
    main()
