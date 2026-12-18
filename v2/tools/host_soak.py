"""Workload 2: scheduled Host instances on two synthetic Portfolio accounts."""
import argparse
import asyncio
from contextlib import ExitStack, closing
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import platform
import sqlite3
import sys
import time

from fl2.host import Host
from offline_dispatch import account_observation, dispatch
from offline_soak import ASSETS, EPOCH, _version, execution
from soak_summary import summarize, _host_summary


class _Prefix:
    def __init__(self):
        self.seq = 0
        self.digest = sha256()

    def advance(self, db, through=None):
        query = 'SELECT seq,body FROM events WHERE seq>?'
        args = (self.seq,)
        if through is not None:
            query += ' AND seq<=?'
            args += (through,)
        for seq, body in db.execute(query + ' ORDER BY seq', args):
            if seq != self.seq + 1:
                raise ValueError('Host journal gap')
            data = body.encode('utf8')
            self.digest.update(len(data).to_bytes(8, 'big'))
            self.digest.update(data)
            self.seq = seq
        return dict(seq=self.seq, sha256=self.digest.hexdigest())


def _verify_history(root, prefixes):
    # Check both markets before opening a writer or creating observation artifacts.
    with ExitStack() as stack:
        dbs = {}
        identities = {}
        for asset in ASSETS:
            uri = (root / f'{asset}-pool.sqlite').absolute().as_uri() + '?mode=ro'
            db = stack.enter_context(closing(sqlite3.connect(uri, uri=True)))
            db.execute('BEGIN')
            dbs[asset] = db
            identities[asset] = json.loads(db.execute('SELECT body FROM events ORDER BY seq LIMIT 1').fetchone()[0]).get('simulation_id')
        with (root/'samples.jsonl').open(encoding='utf8') as stream:
            for line in stream:
                if not line.endswith('\n'):
                    raise ValueError('resolve incomplete record or recovery discrepancy before restart')
                row = json.loads(line)
                for asset, identity in row.get('simulation_ids', {}).items():
                    if identity and identity != identities[asset]:
                        raise ValueError(f'{asset} simulation identity mismatch')
                for asset, point in row.get('prefixes', {}).items():
                    if prefixes[asset].advance(dbs[asset], point['seq']) != point:
                        reason = ' (observation ahead of durable journal)' if prefixes[asset].seq < point['seq'] else ''
                        raise ValueError(f'{asset} observed journal prefix mismatch{reason}')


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


def _sampler(root, stream, segment, backup_size=lambda: None):
    from perf_execution import memory

    cpu = time.process_time()
    start = time.monotonic()

    def storage():
        sizes = _storage(root)
        size = backup_size()
        if size is not None:
            sizes['backup_bytes'] = size
            sizes['observed_storage_bytes'] += size
        return sizes

    def sample(phase, index, *, after_close=None):
        usage = memory()
        row = dict(segment=segment, pid=os.getpid(), phase=phase, index=index,
                   utc=time.time(), elapsed_seconds=time.monotonic()-start,
                   process_cpu_seconds=time.process_time()-cpu,
                   rss_bytes=usage['rss'], process_peak_rss_bytes=usage['peak'],
                   **storage())
        if after_close is not None:
            after_close()
            row['after_close'] = storage()
        print(json.dumps(row,allow_nan=False),file=stream)
    return sample


async def run(root, slots, interval=60., recover_every=60, stock_every=2, pause_at=2,
              resume_at=6, restart=False, *, resource_every=0, clock=None, until=None,
              backup=None, origin_utc=None, backup_every=0):
    import fl2policies

    if (min(slots, recover_every, stock_every) < 1 or not math.isfinite(interval)
            or interval <= 0 or not 0 <= pause_at < resume_at):
        raise ValueError('invalid schedule')
    if type(resource_every) is not int or resource_every < 0:
        raise ValueError('resource cadence must be a nonnegative integer')
    if type(backup_every) is not int or backup_every < 0:
        raise ValueError('invalid backup cadence')
    root = Path(root)
    snapshots = root/'backups'
    backup_bytes = None
    config = dict(workload=2, path='Host/Portfolio/dispatch', slots=slots, interval=interval,
                  synthetic_start=EPOCH, synthetic_step=60, recover_every=recover_every,
                  stride=dict(stock=stock_every, perp=1), pause_at=pause_at, resume_at=resume_at,
                  versions=dict(A=1,B=1), cash=10000, symbol='X', volume=5,
                  prices=dict(stock=100,perp=100000), core=_version(execution,'factorlab-v2',2),
                  policies=_version(fl2policies,'factorlab-policies-v2',1))
    if resource_every:
        config['resource_every'] = resource_every
    metadata = root/'environment.json'
    if backup is not None:
        if restart:
            raise ValueError('restore requires a fresh directory')
        from simulation_backup import restore_dual
        expected = {a: dict(cash=str(config['cash']), instances={
            k: dict(version=v, inputs={}) for k,v in config['versions'].items()}) for a in ASSETS}

        def initialize(stage, points, schedule):
            if schedule['environment'] != config:
                raise ValueError('snapshot schedule mismatch')
            origin = schedule['origin_utc']
            if not math.isfinite(origin) or (origin_utc is not None and origin_utc != origin):
                raise ValueError('snapshot origin mismatch')
            indices = {}
            for a, point in points.items():
                if point['decision'] == -1:
                    indices[a] = -1
                    continue
                index, rem = divmod(point['decision']-EPOCH, 60)
                if rem or not 0 <= index < slots or index % config['stride'][a]:
                    raise ValueError('restored decision outside schedule')
                indices[a] = index
            last = max(indices.values())
            # A partially committed slot still owes dispatch to the other due market.
            base = last + int(all(indices[a] == last for a,s in config['stride'].items() if last%s == 0))
            config.update(observation_start=base, origin_utc=origin,
                          restored_decisions={a:p['decision'] for a,p in points.items()})
            (stage/'environment.json').write_text(json.dumps(config,indent=2),encoding='utf8')
            (stage/'samples.jsonl').touch(exist_ok=False)

        restore_dual(backup, root, expected, initialize=initialize)
    elif origin_utc is not None:
        raise ValueError('origin is only for a fresh restore')
    elif restart:
        env = json.loads(metadata.read_text(encoding='utf8'))
        if 'observation_start' in env:
            config.update(observation_start=env['observation_start'], origin_utc=env['origin_utc'],
                          restored_decisions=env['restored_decisions'])
        if env != config or (root/'summary.json').exists():
            raise ValueError('restart requires the same incomplete workload 2 configuration')
        for asset in ASSETS:
            for suffix in ('pool','market'):
                if not (root/f'{asset}-{suffix}.sqlite').is_file():
                    raise ValueError('missing persisted account or venue')
    else:
        root.mkdir(parents=True)
        metadata.write_text(json.dumps(config,indent=2),encoding='utf8')
    prefixes = {asset: _Prefix() for asset in ASSETS}
    if restart:
        _verify_history(root, prefixes)
    if backup_every:
        from simulation_backup import backup_open_observation, verify_open_observation
        snapshots.mkdir(exist_ok=True)
    if backup_every or (restart and snapshots.is_dir()):
        backup_bytes = sum(f.stat().st_size for f in snapshots.glob('*/*') if f.is_file())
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
        cursors = {a:h.portfolio.account.decision_time for a,h in hosts.items()}
        simulation_ids = {a:h.portfolio.account.simulation_id for a,h in hosts.items()}
        for a, stamp in config.get('restored_decisions', {}).items():
            if stamp > cursors[a]:
                raise ValueError(f'{a} restored baseline ahead of durable decision')
        prior = summarize(root, cursors=cursors) if restart else None
        if prior:
            for asset, identity in prior['history_identity'].items():
                if identity.get('simulation_id') not in (None, simulation_ids[asset]):
                    raise ValueError(f'{asset} simulation identity mismatch')
        if prior and (prior['truncated'] or prior['recovery_consistent'] is False):
            raise ValueError('resolve incomplete record or recovery discrepancy before restart')
        offset = slots-prior['unobserved'] if prior else config.get('observation_start', 0)
        count = prior['executed'] if prior else 0
        log = stack.enter_context((root/'samples.jsonl').open('a' if restart or backup is not None else 'x',encoding='utf8',buffering=1))

        def emit(**record):
            record['prefixes'] = {a:prefixes[a].advance(h.portfolio.db) for a,h in hosts.items()}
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
        emit(kind='start',offset=offset,first=first,committed=committed,simulation_ids=simulation_ids,
             utc=time.time(),python=sys.version,platform=platform.platform(),
             executable=sys.executable,sqlite=sqlite3.sqlite_version,restart=restart,
             **({'backup_every': backup_every} if backup_every else {}))

        if resource_every:
            segment = len(prior['segments']) if prior else 0
            path = root/f'resources-{segment}.jsonl'
            stream = stack.enter_context(path.open('x', encoding='utf8', buffering=1))
            sample_resources = _sampler(root, stream, segment, lambda: backup_bytes)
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
                 accounts={a: account_observation(h.portfolio) for a, h in hosts.items()},
                 observation_time=EPOCH + index * 60 if index is not None else None,
                 **({'observed_utc': time.time()} if index is None else {}),
                 simulation_ids={a:h.portfolio.account.simulation_id for a,h in hosts.items()},
                 **({'report_gaps': pending} if pending else {}))
            if False in consistent.values():
                raise ValueError('host recovery mismatch')

        def quotes(asset, stamp):
            host = hosts[asset]
            index = (stamp-EPOCH)//60
            account = host.portfolio.account
            if stamp > account.decision_time:
                binding = account.state['A']
                schedule = ['host_soak', EPOCH + pause_at * 60, EPOCH + resume_at * 60]
                if pause_at <= index < resume_at and not binding.get('paused'):
                    host._set_paused('A', stamp, True, schedule=schedule)
                elif index >= resume_at and binding.get('pause_schedule') == schedule:
                    host.resume('A', stamp)
            return {'X':dict(price=config['prices'][asset],volume=config['volume'],tradable=True)}

        previous = offset-1

        def observe(event, before):
            nonlocal count, previous, backup_bytes
            count += 1
            index = (event['time']-EPOCH)//60
            if count % recover_every == 0:
                verify(index)
            markets = {}
            for asset, status in event['markets'].items():
                account = hosts[asset].portfolio.account
                if asset in committed and committed[asset]['time'] == event['time']:
                    status = 'already_committed'
                markets[asset] = dict(status=status, simulation_id=account.simulation_id,
                                      paused=account.state['A'].get('paused',False),
                                      nav=account.snapshot()['nav'],decision_time=account.decision_time,
                                      steps={k:v['state'].get('step',0) for k,v in account.state.items()})
                if asset in event.get('dispatch', {}):
                    markets[asset]['dispatch'] = event['dispatch'][asset]
                else:
                    markets[asset]['account'] = account_observation(hosts[asset].portfolio)
                if asset in event.get('report_gaps', ()):
                    markets[asset]['report_gap'] = True
            extra = {}
            if backup_every and count % backup_every == 0:
                target = snapshots/str(index)
                if all(m['decision_time'] == event['time'] for m in markets.values()):
                    portfolios = {a: h.portfolio for a,h in hosts.items()}
                    replay = all(m['status'] == 'already_committed' for m in markets.values())
                    existing = replay and target.exists()
                    begin = clock()
                    try:
                        if existing:
                            verify_open_observation(root, target, portfolios)
                        else:
                            backup_open_observation(root, target, portfolios)
                        size = sum(f.stat().st_size for f in target.iterdir())
                    except (OSError, sqlite3.Error, ValueError) as error:
                        result = dict(status='failed', error=str(error))
                    else:
                        result = dict(status='saved', bytes=size)
                        if not existing:
                            backup_bytes += size
                    if existing:
                        result['verification_seconds'] = clock()-begin
                    else:
                        result['seconds'] = clock()-begin
                else:
                    result = dict(status='uncommitted', seconds=0)
                extra['backup'] = result
            emit(kind='sample',index=index,time=event['time'],utc=time.time(),markets=markets,
                 seconds=clock()-before,lateness=event['lag'],missed=index-previous-1,**extra)
            previous = index
            if resource_every and count % resource_every == 0:
                sample_resources('sample', index)

        if first < slots:
            due = {a:range(EPOCH+((first+s-1)//s)*s*60,EPOCH+slots*60,s*60)
                   for a,s in config['stride'].items()}
            wall_start = None
            if 'origin_utc' in config:
                wall_start = clock() + (config['origin_utc'] - time.time()) + first*interval
            await dispatch(hosts,start=EPOCH+first*60,slots=slots-first,interval=60,due=due,
                           quotes=quotes,clock=clock,until=until,wall_interval=interval,observe=observe,wall_start=wall_start)
        if count % recover_every or previous < offset:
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
    parser.add_argument('--backup-every',type=int,default=0,
                        help='save to ROOT/backups/<slot index> every N observed slots (0 disables)')
    parser.add_argument('--backup',type=Path,
                        help='start a separate local simulation in a new root using snapshot-time controls')
    parser.add_argument('--origin-utc',type=float,help='optional assertion against backup slot-zero UTC seconds')
    parser.add_argument('--restart',action='store_true',
                        help='resume an interrupted run in place; only retained history can be checked')
    print(json.dumps(asyncio.run(run(**vars(parser.parse_args())))))
