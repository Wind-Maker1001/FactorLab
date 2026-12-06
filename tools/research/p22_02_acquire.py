"""Acquire separate dividend and issuer split-history evidence; never execute responses."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess

ISSUERS = {symbol: 'https://www.splithistory.com/' + symbol.lower() + '/'
           for symbol in ('MSFT', 'COST', 'PEP')}


def acquire(output):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    requests = [(symbol, 'dividends',
        f'https://api.nasdaq.com/api/quote/{symbol}/dividends?assetclass=stocks&fromdate=01%2F01%2F2018&todate=12%2F31%2F2025&limit=1000')
        for symbol in ISSUERS]
    requests += [(symbol, 'splits', url) for symbol, url in ISSUERS.items()]
    def fetch(request):
        symbol, kind, url = request
        directory = output / (symbol + '-' + kind)
        directory.mkdir()
        target = directory / ('response.json' if kind == 'dividends' else 'response.html')
        command = ['curl', '--max-time', '60', '-L', '-s', '-A', 'Mozilla/5.0',
                   url, '-o', str(target), '-w', '%{http_code}']
        result = subprocess.run(command, capture_output=True, text=True, timeout=70)
        record = dict(symbol=symbol, kind=kind, url=url, http_status=result.stdout,
                      exit_code=result.returncode, retrieved_at=datetime.now(timezone.utc).isoformat(),
                      file=target.relative_to(output).as_posix())
        if result.returncode == 0:
            record['sha256'] = sha256(target.read_bytes()).hexdigest()
        return record
    with ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(fetch, requests))
    (output / 'receipts.json').write_text(json.dumps(records, indent=2) + '\n', encoding='utf-8')
    for record in records:
        print(json.dumps(record), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    acquire(parser.parse_args().output)
