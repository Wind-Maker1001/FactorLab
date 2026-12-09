"""Compare daily-report readers in fresh processes using a historical JSONL fixture."""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import psutil

NOW = 1_800_000_000.0


def worker(source, fixture, output):
    name = 'factorlab.integrations.binance_futures_trading._e001_benchmark'
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    process = psutil.Process()
    before_io = process.io_counters()
    start = time.process_time()
    report = module.generate_daily_report(
        fixture, now=NOW, alert_config=module.AlertDeliveryConfig(),
        backup_root=Path(fixture) / 'no-backups',
    )
    cpu = time.process_time() - start
    after_io = process.io_counters()
    memory = process.memory_info()
    Path(output).write_text(json.dumps(report, sort_keys=True), encoding='utf-8')
    print(json.dumps(dict(cpu_seconds=cpu, peak_rss_bytes=memory.peak_wset,
                          read_bytes=after_io.read_bytes - before_io.read_bytes)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline')
    parser.add_argument('--rows', type=int, default=100000)
    parser.add_argument('--worker', nargs=3)
    args = parser.parse_args()
    if args.worker:
        worker(*args.worker)
        return
    current = Path(__file__).resolve().parents[1] / 'src/factorlab/integrations/binance_futures_trading/demo_cloud_monitor.py'
    with tempfile.TemporaryDirectory(prefix='factorlab-e001-') as directory:
        root = Path(directory)
        with (root / 'samples.jsonl').open('w', encoding='utf-8') as stream:
            for i in range(args.rows):
                row = dict(observed_at=NOW - (args.rows - 1 - i) * 60,
                           pid=1 + i // 20000, alive=True, ready=True,
                           api_metrics={'count': i % 20000},
                           payload='x' * 2048)
                if i == 0:
                    row['strategy_release'] = {'events': [{'seq': 1, 'at': NOW}]}
                stream.write(json.dumps(row) + '\n')
            stream.write('{bad\n[]\nnull\n')
        with (root / 'alert-events.jsonl').open('w', encoding='utf-8') as stream:
            for i in range(args.rows):
                stream.write(json.dumps(dict(observed_at=NOW - i * 60, event='ALERT_FIRING')) + '\n')
        results = {}
        for label, source in [('before', args.baseline), ('after', str(current))]:
            result = subprocess.run([sys.executable, __file__, args.baseline, '--worker',
                                     source, directory, str(root / (label + '.json'))],
                                    text=True, capture_output=True, check=True)
            results[label] = json.loads(result.stdout)
        results['reports_equal'] = (root / 'before.json').read_bytes() == (root / 'after.json').read_bytes()
        results['sample_rows'] = args.rows
        results['input_bytes'] = sum((root / name).stat().st_size for name in ['samples.jsonl', 'alert-events.jsonl'])
        print(json.dumps(results, indent=2))
        if not results['reports_equal']:
            raise SystemExit('reports differ')


if __name__ == '__main__':
    main()
