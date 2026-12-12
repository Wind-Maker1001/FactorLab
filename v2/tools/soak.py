"""Real-time dual-account soak; one synthetic session minute per wall minute."""
import asyncio
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import time

from fl2.execution import Book, execute
from fl2policies import rules, decide
from fl2.venues import Venue


def run(root, minutes):
    loop = asyncio.new_event_loop()
    group = Path('/sys/fs/cgroup') / Path('/proc/self/cgroup').read_text().strip().split(':')[-1].lstrip('/')
    package = rules('garch11')
    with ExitStack() as stack:
        stack.callback(loop.close)
        log = stack.enter_context((root / 'samples.jsonl').open('x', buffering=1))
        accounts = {}
        for asset in ('stock', 'perp'):
            book = stack.enter_context(Book(root / asset, asset))
            venue = Venue(root / (asset + '-remote'), asset)
            stack.callback(venue.db.close)
            accounts[asset] = book, venue
        start = loop.time()

        def sample(index):
            now = int(time.time())
            before = loop.time()
            nav = {}
            for asset, (book, venue) in accounts.items():
                day = now // 86400 * 86400
                forecast = dict(asset=asset, unit='pct^2', horizon='1-session', model='garch11', observed_at=day, published_at=day,
                                expires_at=day+86400, variance=1.2)
                tick = dict(price=str(100 + index % 3), volume=5, tradable=True, time=now)
                row, = execute(book, venue, [(tick, forecast)], package, decide)
                nav[asset] = row['nav']
                if index % 60 == 0:
                    book.checkpoint()
            print(json.dumps(dict(index=index, utc=now, nav=nav, seconds=loop.time()-before,
                                  memory=int((group / 'memory.current').read_text()),
                                  peak=int((group / 'memory.peak').read_text()))), file=log)
            following = max(index + 1, int((loop.time() - start) // 60) + 1)
            if following < minutes:
                loop.call_at(start + following * 60, sample, following)
            else:
                loop.stop()

        errors = []
        def stop_on_error(loop, context):
            errors.append(context['exception'])
            loop.stop()
        loop.set_exception_handler(stop_on_error)
        loop.call_soon(sample, 0)
        loop.run_forever()
        if errors:
            raise errors[0]


if __name__ == '__main__':
    run(Path(sys.argv[1]), int(sys.argv[2]))
