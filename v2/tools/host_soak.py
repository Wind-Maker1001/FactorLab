"""Workload 2: scheduled Host instances on two synthetic Portfolio accounts."""
import argparse
import asyncio
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import platform
import sqlite3
import sys
import time

from fl2.host import Host
from offline_dispatch import dispatch
from offline_soak import ASSETS, EPOCH, _version, execution, fl2policies
from soak_summary import summarize, _host_summary


def strategy(asset, now, forecast, state, config):
    owner = config['instance']
    step = state.get('step', 0)
    quantity = (2 if owner == 'A' else 1) + (step//2)%2
    return {owner: dict(symbol='X', quantity=quantity, expires_at=now+60)}, {'step': step+1}


def _storage(root):
    sizes = dict(sqlite_main_bytes=0, sqlite_wal_bytes=0, sqlite_shm_bytes=0)
    for asset in ASSETS:
        for suffix in ('pool','market'):
            name = f'{asset}-{suffix}.sqlite'
            sizes['sqlite_main_bytes'] += (root/name).stat().st_size
            for sidecar in ('wal','shm'):
                path = root/(name+'-'+sidecar)
                try:
                    sizes[f'sqlite_{sidecar}_bytes'] += path.stat().st_size
                except FileNotFoundError:
                    pass  # SQLite removes sidecars on close/checkpoint.
    sizes['sqlite_bytes'] = sum(sizes.values())
    sizes['samples_log_bytes'] = (root/'samples.jsonl').stat().st_size
    sizes['resources_log_bytes'] = sum(f.stat().st_size for f in root.glob('resources-*.jsonl'))
    sizes['observed_storage_bytes'] = sizes['sqlite_bytes'] + sizes['samples_log_bytes'] + sizes['resources_log_bytes']
    return sizes


def _sampler(root, stream, segment):
    from perf_execution import memory

    cpu = time.process_time()
    start = time.monotonic()

    def sample(phase, index, *, after_close=None):
        usage = memory()
        row = dict(segment=segment, pid=os.getpid(), phase=phase, index=index,
                   utc=time.time(), elapsed_seconds=time.monotonic()-start,
                   process_cpu_seconds=time.process_time()-cpu,
                   rss_bytes=usage['rss'], process_peak_rss_bytes=usage['peak'],
                   **_storage(root))
        if after_close is not None:
            after_close()
            row['after_close'] = _storage(root)
        print(json.dumps(row,allow_nan=False),file=stream)
    return sample


async def run(root, slots, interval=60., recover_every=60, stock_every=2, pause_at=2,
              resume_at=6, restart=False, *, resource_every=0, clock=None, until=None):
    if (min(slots, recover_every, stock_every) < 1 or not math.isfinite(interval)
            or interval <= 0 or not 0 <= pause_at < resume_at):
        raise ValueError('invalid schedule')
    if type(resource_every) is not int or resource_every < 0:
        raise ValueError('resource cadence must be a nonnegative integer')
    root = Path(root)
    config = dict(workload=2, path='Host/Portfolio/dispatch', slots=slots, interval=interval,
                  synthetic_start=EPOCH, synthetic_step=60, recover_every=recover_every,
                  stride=dict(stock=stock_every, perp=1), pause_at=pause_at, resume_at=resume_at,
                  versions=dict(A=1,B=1), cash=10000, symbol='X', volume=5,
                  prices=dict(stock=100,perp=100000), core=_version(execution,'factorlab-v2',2),
                  policies=_version(fl2policies,'factorlab-policies-v2',1))
    if resource_every:
        config['resource_every'] = resource_every
    metadata = root/'environment.json'
    if restart:
        env = json.loads(metadata.read_text(encoding='utf8'))
        if env != config or (root/'summary.json').exists():
            raise ValueError('restart requires the same incomplete workload 2 configuration')
        for asset in ASSETS:
            for suffix in ('pool','market'):
                if not (root/f'{asset}-{suffix}.sqlite').is_file():
                    raise ValueError('missing persisted account or venue')
    else:
        root.mkdir(parents=True)
        metadata.write_text(json.dumps(config,indent=2),encoding='utf8')
    loop = asyncio.get_running_loop()
    if clock is None:
        clock = loop.time
    if until is None:
        async def until(deadline):
            if clock() < deadline:
                ready = loop.create_future()
                timer = loop.call_at(deadline,ready.set_result,None)
                try:
                    await ready
                finally:
                    timer.cancel()

    installed = {owner:(version,strategy) for owner,version in config['versions'].items()}
    with ExitStack() as stack:
        def open_host(asset):
            h = Host(root,asset,installed,cash=config['cash'])
            return h

        host_stack = stack.enter_context(ExitStack())
        hosts = {}
        for a in ASSETS:
            hosts[a] = open_host(a)
            host_stack.callback(lambda asset=a: hosts[asset].close())
        prior = summarize(root) if restart else None
        if prior and (prior['truncated'] or prior['recovery_consistent'] is False):
            raise ValueError('resolve incomplete record or recovery discrepancy before restart')
        offset = slots-prior['unobserved'] if prior else 0
        count = prior['executed'] if prior else 0
        log = stack.enter_context((root/'samples.jsonl').open('a' if restart else 'x',encoding='utf8',buffering=1))

        def emit(**record):
            print(json.dumps(record,allow_nan=False),file=log)

        # Save each market's commit before a later tick can replace its cursor.
        # A second restart may see the same cursor, or a newer unlogged one.
        committed = {}
        for asset, host in hosts.items():
            account = host.portfolio.account
            if account.decision_time >= EPOCH+offset*60:
                committed[asset] = dict(time=account.decision_time,
                                        paused=account.state['A'].get('paused',False),
                                        steps={k:v['state'].get('step',0) for k,v in account.state.items()})
        first = max([offset]+[(v['time']-EPOCH)//60 for v in committed.values()])
        emit(kind='start',offset=offset,first=first,committed=committed,
             utc=time.time(),python=sys.version,platform=platform.platform(),
             executable=sys.executable,sqlite=sqlite3.sqlite_version,restart=restart)

        if resource_every:
            segment = len(prior['segments']) if prior else 0
            path = root/f'resources-{segment}.jsonl'
            stream = stack.enter_context(path.open('x', encoding='utf8', buffering=1))
            sample_resources = _sampler(root, stream, segment)
            sample_resources('start', None)

        pending = []

        def verify(index):
            if resource_every:
                sample_resources('before_recovery', index)
            begin = clock()
            consistent = {}
            pending.clear()
            for asset in ASSETS:
                p = hosts[asset].portfolio
                before = json.loads(p.dump())
                control = p.account.control
                stamp = p.venue.time
                p.close()
                hosts[asset] = open_host(asset)
                p = hosts[asset].portfolio
                # Receipt of previously missing facts may legitimately change the pool.
                if before != json.loads(p.dump()):
                    consistent[asset] = False
                    continue
                synced = p.resume(stamp) if control == 'RUNNING' else p.reconcile(stamp)
                if not synced and p.account.remote_cursor < p.venue.report_tail:
                    pending.append(asset)
                    consistent[asset] = None
                    continue
                consistent[asset] = (synced and p.account.control == control
                                     and p.account.position('X') == p.venue.position('X'))
                if consistent[asset]:
                    p.checkpoint()
            emit(kind='recovery',count=count,seconds=clock()-begin,consistent=consistent,
                 **({'report_gaps': pending} if pending else {}))
            if False in consistent.values():
                raise ValueError('host recovery mismatch')

        def quotes(asset, stamp):
            host = hosts[asset]
            index = (stamp-EPOCH)//60
            account = host.portfolio.account
            if stamp > account.decision_time:
                paused = pause_at <= index < resume_at
                if paused != account.state['A'].get('paused',False):
                    (host.pause if paused else host.resume)('A',stamp)
            return {'X':dict(price=config['prices'][asset],volume=config['volume'],tradable=True)}

        previous = offset-1

        def observe(event, before):
            nonlocal count, previous
            count += 1
            index = (event['time']-EPOCH)//60
            markets = {}
            for asset, status in event['markets'].items():
                account = hosts[asset].portfolio.account
                if asset in committed and committed[asset]['time'] == event['time']:
                    status = 'already_committed'
                markets[asset] = dict(status=status, paused=account.state['A'].get('paused',False),
                                      nav=account.snapshot()['nav'],decision_time=account.decision_time,
                                      steps={k:v['state'].get('step',0) for k,v in account.state.items()})
                if asset in event.get('report_gaps', ()):
                    markets[asset]['report_gap'] = True
            if count % recover_every == 0:
                verify(index)
            emit(kind='sample',index=index,time=event['time'],utc=time.time(),markets=markets,
                 seconds=clock()-before,lateness=event['lag'],missed=index-previous-1)
            previous = index
            if resource_every and count % resource_every == 0:
                sample_resources('sample', index)

        if first < slots:
            due = {a:range(EPOCH+((first+s-1)//s)*s*60,EPOCH+slots*60,s*60)
                   for a,s in config['stride'].items()}
            await dispatch(hosts,start=EPOCH+first*60,slots=slots-first,interval=60,due=due,
                           quotes=quotes,clock=clock,until=until,wall_interval=interval,observe=observe)
        if count % recover_every or not count or first >= slots:
            verify(previous if previous >= offset else None)
        if resource_every:
            sample_resources('end', previous if previous >= offset else None, after_close=host_stack.close)
        if pending:
            return summarize(root)
        final = _host_summary(root, config, True)
        stage = root/'summary.tmp'
        stage.write_text(json.dumps(final,indent=2),encoding='utf8')
        stage.replace(root/'summary.json')
        return final


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('--slots',type=int,required=True)
    parser.add_argument('--interval',type=float,default=60.)
    parser.add_argument('--recover-every',type=int,default=60)
    parser.add_argument('--stock-every',type=int,default=2)
    parser.add_argument('--pause-at',type=int,default=2)
    parser.add_argument('--resume-at',type=int,default=6)
    parser.add_argument('--resource-every',type=int,default=0)
    parser.add_argument('--restart',action='store_true')
    print(json.dumps(asyncio.run(run(**vars(parser.parse_args())))))
