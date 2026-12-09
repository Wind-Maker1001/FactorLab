"""Compare diagnostic retention over repeated isolated market-data requests."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
import tracemalloc

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['before', 'after'])
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.mode:
        from factorlab.integrations.alpaca.market_data import client
        from factorlab.strategies.worker import _process_memory
        if args.mode == 'before':
            source = subprocess.check_output(['git', 'show', '0fbbd4e8:src/factorlab/integrations/alpaca/market_data/client.py'], cwd=ROOT)
            exec(compile(source, client.__file__, 'exec'), client.__dict__)
        request = client.MarketDataClient(client.Credentials('fixture', 'fixture'), feed='iex',
                                         request=lambda *_: client.Response(200, {}, {}))
        tracemalloc.start()
        started, cpu = time.perf_counter(), time.process_time()
        checkpoints = []
        for index in range(100000):
            request.latest('quotes', ['AAPL'])
            if index in (9999, 49999, 99999):
                current, peak = tracemalloc.get_traced_memory()
                checkpoints.append(dict(requests=index + 1, retained=len(request.evidence),
                                        allocated_bytes=current, peak_allocated_bytes=peak,
                                        memory=_process_memory()))
        print(json.dumps(dict(mode=args.mode, requests=100000, seconds=time.perf_counter() - started,
                              cpu_seconds=time.process_time() - cpu, checkpoints=checkpoints)))
        return
    results = [json.loads(subprocess.check_output([sys.executable, '-I', str(Path(__file__).resolve()),
               '--mode', mode], cwd=ROOT)) for mode in ('before', 'after')]
    encoded = json.dumps(dict(python=sys.version, platform=sys.platform, results=results), indent=2) + '\n'
    if args.output:
        args.output.write_text(encoded, encoding='utf-8')
    print(encoded)


if __name__ == '__main__':
    main()
