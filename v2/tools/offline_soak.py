"""Offline dual-account workload using V2's SQLite execution host."""
import argparse
import asyncio
from contextlib import ExitStack
from importlib.metadata import version
import json
import math
import platform
from pathlib import Path
import sqlite3
import sys
import time
import tomllib

from fl2 import execution
from fl2.venues import Venue


ASSETS = ('stock', 'perp')
EPOCH = 1735689600


def _version(module, name, depth):
    path = Path(module.__file__).resolve()
    project = path.parents[depth]/'pyproject.toml'
    if project.is_file():
        data = tomllib.loads(project.read_text(encoding='utf8'))['project']
        if data['name'] == name:
            return data['version']
    return version(name)


def _accounts(stack, root):
    accounts = {}
    for asset in ASSETS:
        book = stack.enter_context(execution.Book(root/f'{asset}.sqlite', asset))
        venue = Venue(root/f'{asset}-venue.sqlite', asset)
        stack.callback(venue.db.close)
        accounts[asset] = book, venue
    return accounts


def _tick(asset, index, stamp):
    day = stamp//86400*86400
    forecast = dict(asset=asset, unit='pct^2', horizon='1-session', model='garch11',
                    observed_at=day, published_at=day, expires_at=day+86400, variance=1.2)
    price = (100+index%3) if asset == 'stock' else (200-index%5)
    return dict(price=str(price), volume=5, tradable=True, time=stamp), forecast


async def _schedule(slots, interval, clock, until, sample, *, start=None):
    if start is None:
        start = clock()
    previous = -1
    while previous+1 < slots:
        deadline = start+(previous+1)*interval
        await until(deadline)
        now = clock()
        index = max(previous+1, math.floor((now-start)/interval))
        if index >= slots:
            break
        sample(index, index-previous-1, now-(start+index*interval))
        previous = index
    return slots-previous-1


async def run(root, slots, interval=60., recover_every=60):
    import fl2policies

    if slots < 1 or recover_every < 1 or not math.isfinite(interval) or interval <= 0:
        raise ValueError('positive slots, interval and recovery cadence required')
    loop = asyncio.get_running_loop()
    clock = loop.time
    root = Path(root)
    root.mkdir(parents=True)
    package = fl2policies.rules('garch11')
    env = dict(workload=1, started_utc=time.time(), python=sys.version, executable=sys.executable,
               platform=platform.platform(), sqlite=sqlite3.sqlite_version,
               core=_version(execution, 'factorlab-v2', 2),
               policies=_version(fl2policies, 'factorlab-policies-v2', 1),
               slots=slots, interval=interval, recover_every=recover_every, rules=package,
               synthetic_start=EPOCH, synthetic_step=60)
    (root/'environment.json').write_text(json.dumps(env, indent=2), encoding='utf8')
    summary = dict(executed=0, missed=0, overruns=0, recoveries=0, max_seconds=0.,
                   max_lateness=0., fills={a: 0 for a in ASSETS})
    with ExitStack() as stack:
        log = stack.enter_context((root/'samples.jsonl').open('x', buffering=1))
        handles = stack.enter_context(ExitStack())
        accounts = _accounts(handles, root)

        def verify(stamp):
            nonlocal accounts
            before = clock()
            snapshots = {a: book.account.snapshot() for a, (book, _) in accounts.items()}
            states = {a: json.loads(book.dump()) for a, (book, _) in accounts.items()}
            handles.close()
            recovered = execution.recover(root, now=stamp)
            accounts = _accounts(handles, root)
            matches = {a: recovered[a] == snapshots[a] and json.loads(book.dump()) == states[a]
                       for a, (book, _) in accounts.items()}
            print(json.dumps(dict(kind='recovery', time=stamp, consistent=matches,
                                  seconds=clock()-before)), file=log)
            if not all(matches.values()):
                raise ValueError('recovered account state differs from pre-close state')
            summary['recoveries'] += 1

        def sample(index, missed, lateness):
            before = clock()
            stamp = EPOCH + index*60
            markets = {}
            summary['executed'] += 1
            summary['missed'] += missed
            for asset, (book, venue) in accounts.items():
                begin = clock()
                row, = execution.execute(book, venue, [_tick(asset,index,stamp)], package, fl2policies.decide)
                fills = len(row['fills'])
                summary['fills'][asset] += fills
                markets[asset] = dict(nav=row['nav'], fills=fills, seconds=clock()-begin)
            if summary['executed'] % recover_every == 0:
                verify(stamp)
                for book, _ in accounts.values():
                    book.checkpoint()
            elapsed = clock()-before
            summary['overruns'] += int(elapsed+lateness > interval)
            summary['max_seconds'] = max(summary['max_seconds'], elapsed)
            summary['max_lateness'] = max(summary['max_lateness'], lateness)
            print(json.dumps(dict(kind='sample', index=index, utc=time.time(), time=stamp, markets=markets,
                                  seconds=elapsed, lateness=lateness, missed=missed)), file=log)

        async def until(deadline):
            if clock() < deadline:
                ready = loop.create_future()
                timer = loop.call_at(deadline, ready.set_result, None)
                try:
                    await ready
                finally:
                    timer.cancel()

        start = clock()
        trailing = await _schedule(slots, interval, clock, until, sample)
        summary['missed'] += trailing
        if summary['executed'] % recover_every:
            verify(accounts['stock'][0].account.time)
        summary['elapsed'] = clock()-start
    (root/'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf8')
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('--slots', type=int, required=True)
    parser.add_argument('--interval', type=float, default=60.)
    parser.add_argument('--recover-every', type=int, default=60)
    print(json.dumps(asyncio.run(run(**vars(parser.parse_args())))))
