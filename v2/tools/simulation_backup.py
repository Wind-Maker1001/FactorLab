"""Offline stock/perp pair snapshots. Destination must not exist.

Use a trusted manifest: hashes detect mixed files, not a replaced bundle or an
older complete snapshot. Callbacks must tolerate replay after restoration.
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import sqlite3
import sys
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from fl2.host import _BoundPortfolio as Portfolio


def _names(asset):
    if asset not in ('stock', 'perp'):
        raise ValueError('unknown market')
    return (f'{asset}-pool.sqlite', f'{asset}-market.sqlite')


def _digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _point(p):
    a = p.account
    return dict(simulation_id=a.simulation_id, asset=a.asset,
                event=p.db.execute('SELECT max(seq) FROM events').fetchone()[0],
                decision=a.decision_time, cursor=a.remote_cursor,
                tail=p.venue.report_tail, clock=p.venue.time)


def _publish(stage, target):
    # POSIX rename can replace an existing empty directory.
    if os.name == 'nt':
        stage.rename(target)
    elif sys.platform.startswith('linux'):
        import ctypes
        rename = ctypes.CDLL(None, use_errno=True).renameat2
        if rename(-100, os.fsencode(stage), -100, os.fsencode(target), 1):
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), str(target))
    else:
        raise NotImplementedError('atomic no-replace directory rename required')


@contextmanager
def _stage(target):
    target = Path(target).absolute()
    if os.path.lexists(target):
        raise FileExistsError(target)
    with TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / 'pair'
        stage.mkdir()
        yield stage
        _publish(stage, target)


_DUAL = ('stock', 'perp')


def _configuration(portfolios):
    config = {}
    for asset, p in portfolios.items():
        opening = json.loads(p.db.execute('SELECT body FROM events ORDER BY seq LIMIT 1').fetchone()[0])
        instances = {owner: dict(version=b['version'], inputs=b.get('inputs', {}))
                     for owner, b in p.account.state.items()}
        if 'adapter_scope' in opening:
            raise ValueError('external venue is not part of a simulation snapshot')
        config[asset] = dict(cash=opening['cash'], instances=instances)
    return config


def _schedule(source):
    env = json.loads((source / 'environment.json').read_text(encoding='utf8'))
    if env['workload'] != 2 or set(env['stride']) != set(_DUAL):
        raise ValueError('expected dual Host observation')
    with (source / 'samples.jsonl').open(encoding='utf8') as stream:
        line = stream.readline()
    if not line.endswith('\n') or (first := json.loads(line))['kind'] != 'start':
        raise ValueError('missing initial observation clock')
    origin = env.pop('origin_utc', first['utc'])
    if not math.isfinite(origin) or first['offset'] != env.pop('observation_start', 0):
        raise ValueError('inconsistent initial observation')
    env.pop('restored_decisions', None)
    return dict(environment=env, origin_utc=origin)


def _backup(source, assets, target, *, observation=False):
    names = [n for asset in assets for n in _names(asset)]
    for name in names:
        if not (Path(source) / name).is_file():
            raise FileNotFoundError(Path(source) / name)
    with _stage(target) as stage:
        with ExitStack() as stack:
            opened = {a: stack.enter_context(Portfolio(source, a)) for a in assets}
            points, manifest = _copy_snapshot(source, assets, stage, opened, observation)
        _finish(stage, names, manifest)
    return points


def _manifest(source, assets, opened, observation):
    points = {a: _point(p) for a, p in opened.items()}
    if assets == _DUAL:
        manifest = dict(version=2, points=points, config=_configuration(opened))
    else:
        manifest = dict(version=1, point=points[assets[0]])
    if observation:
        manifest.update(version=3, schedule=_schedule(Path(source)))
    return points, manifest


def _copy_snapshot(source, assets, stage, opened, observation):
    points, manifest = _manifest(source, assets, opened, observation)
    for asset, p in opened.items():
        for name, db in zip(_names(asset), (p.db, p.venue.db)):
            with closing(sqlite3.connect(stage / name)) as dest:
                db.backup(dest, pages=128)
    return points, manifest


def _finish(stage, names, manifest):
    manifest['sha256'] = {n: _digest(stage / n) for n in names}
    (stage / 'manifest.json').write_text(json.dumps(manifest, sort_keys=True), encoding='utf8')


def backup_open_observation(source, target, portfolios):
    """Borrow both idle writers between committed slots on their owning thread."""
    opened = {a: portfolios[a] for a in _DUAL}
    with _stage(target) as stage:
        points, manifest = _copy_snapshot(source, _DUAL, stage, opened, True)
        _finish(stage, [n for a in _DUAL for n in _names(a)], manifest)
    return points


def verify_open_observation(source, target, portfolios):
    """Check an already published observation against the recovered slot without changing it."""
    opened = {a: portfolios[a] for a in _DUAL}
    points, expected = _manifest(source, _DUAL, opened, True)
    manifest = json.loads((target/'manifest.json').read_text(encoding='utf8'))
    if not isinstance(manifest, dict) or 'sha256' not in manifest:
        raise ValueError('missing snapshot manifest or hashes')
    hashes = manifest.pop('sha256')
    if manifest != expected:
        raise ValueError('snapshot does not match recovered observation')
    # Portfolio recovery writes sidecars; verify the databases on a disposable copy.
    with TemporaryDirectory(dir=target.parent) as tmp:
        _restore(target, Path(tmp)/'verified', points, hashes, expected['config'])


def backup(source, asset, target):
    return _backup(source, (asset,), target)[asset]


def backup_dual(source, target):
    return _backup(source, _DUAL, target)


def backup_observation(source, target):
    return _backup(source, _DUAL, target, observation=True)


def _restore(source, target, points, hashes, config=None, initialize=None):
    names = [n for a in points for n in _names(a)]
    with _stage(target) as stage:
        for name in names:
            shutil.copyfile(source / name, stage / name)
        if {n: _digest(stage / n) for n in names} != hashes:
            raise ValueError('snapshot content mismatch')
        with ExitStack() as stack:
            opened = {a: stack.enter_context(Portfolio(stage, a)) for a in points}
            if {a: _point(p) for a, p in opened.items()} != points:
                raise ValueError('snapshot recovery point mismatch')
            if config is not None and _configuration(opened) != config:
                raise ValueError('persisted Host configuration mismatch')
        for a in points:
            (stage / (a + '-pool.sqlite.lock')).unlink()
        if initialize is not None:
            initialize(stage, points)


def restore(source, target):
    source = Path(source)
    manifest = json.loads((source / 'manifest.json').read_text(encoding='utf8'))
    if manifest['version'] != 1:
        raise ValueError('unsupported snapshot version')
    point = manifest['point']
    _restore(source, target, {point['asset']: point}, manifest['sha256'])
    return point


def restore_dual(source, target, expected, *, initialize=None):
    """Expected maps each market to opening cash (text) and Host version/input bindings."""
    source = Path(source)
    manifest = json.loads((source / 'manifest.json').read_text(encoding='utf8'))
    if manifest['version'] not in (2, 3) or set(manifest['points']) != set(_DUAL):
        raise ValueError('dual market snapshot required')
    if set(expected) != set(_DUAL) or manifest['config'] != expected:
        raise ValueError('unexpected Host configuration')
    points = {a: manifest['points'][a] for a in _DUAL}
    if initialize is not None and manifest['version'] != 3:
        raise ValueError('observation snapshot required')
    _restore(source, target, points, manifest['sha256'], expected,
             (lambda stage, points: initialize(stage, points, manifest['schedule'])) if initialize else None)
    return points


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(required=True)
    for fn in (backup, restore, backup_dual, restore_dual, backup_observation):
        cmd = actions.add_parser(fn.__name__)
        cmd.set_defaults(fn=fn)
        cmd.add_argument('source', type=Path)
        if fn is backup:
            cmd.add_argument('asset', choices=('stock', 'perp'))
        cmd.add_argument('target', type=Path)
        if fn is restore_dual:
            cmd.add_argument('expected', type=lambda path: json.loads(Path(path).read_text(encoding='utf8')))
    args = vars(parser.parse_args())
    action = args.pop('fn')
    print(json.dumps(action(**args)))
