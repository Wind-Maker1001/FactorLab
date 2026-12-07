"""Read-only installed runtime inventory; release presence does not imply admission."""
from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
from pathlib import Path
import shlex
import subprocess

from .app_health import UNITS
from .runtime_capacity import filesystem_metrics

PROPERTIES = ('Id', 'LoadState', 'ActiveState', 'SubState', 'MainPID', 'InvocationID',
              'ExecMainStartTimestamp', 'NRestarts', 'WorkingDirectory',
              'FragmentPath', 'DropInPaths', 'Environment')
PUBLIC_ENV = ('PYTHONPATH', 'FACTORLAB_DEMO_STATE_ROOT', 'FACTORLAB_ALPACA_STATE_ROOT')


def unit_properties(unit):
    output = subprocess.check_output(
        ['systemctl', 'show', unit, '--property=' + ','.join(PROPERTIES)], text=True)
    values = {key: value for line in output.splitlines() if '=' in line
              for key, value in [line.split('=', 1)] if key in PROPERTIES}
    environment = dict(item.split('=', 1) for item in shlex.split(values.pop('Environment', '')))
    values['environment'] = {key: environment[key] for key in PUBLIC_ENV if key in environment}
    return values


def process_identity(pid, proc=Path('/proc')):
    root = proc / str(pid)
    try:
        argv = root.joinpath('cmdline').read_bytes().decode().rstrip('\0').split('\0')
        environment = dict(part.split('=', 1) for part in
                           root.joinpath('environ').read_bytes().decode().split('\0') if '=' in part)
        # Field 22 is stable across PID reuse, even when comm contains spaces.
        start_ticks = root.joinpath('stat').read_text().rsplit(')', 1)[1].split()[19]
        revision = argv[argv.index('--revision') + 1] if '--revision' in argv else None
        interpreter = Path(argv[0])
        if revision is None and '-I' in argv and interpreter.is_absolute():
            release = interpreter.parent.parent.parent
            if (interpreter.parent.name == 'bin' and interpreter.parent.parent.name == 'venv'
                    and release.parent.name == 'releases' and len(release.name) == 40
                    and all(char in '0123456789abcdef' for char in release.name)):
                revision = release.name
        return dict(status='OBSERVED', pid=pid, start_ticks=int(start_ticks),
                    executable=str(root.joinpath('exe').resolve(strict=True)),
                    interpreter=argv[0], revision=revision,
                    pythonpath=environment.get('PYTHONPATH'))
    except (FileNotFoundError, ProcessLookupError):
        return dict(status='PROCESS_EXITED', pid=pid)


def release_inventory(base):
    base = Path(base)
    current = base / 'current'
    previous = base / 'previous-release'
    release = current.resolve(strict=True) if current.is_symlink() else None
    result = dict(current=str(release) if release else None,
                  previous=previous.read_text().strip() if previous.is_file() else None,
                  rollback_status='REQUIRES_RUNTIME_AND_STATE_ADMISSION')
    if release is not None:
        revision = release / 'revision'
        dependencies = release / 'dependencies.txt'
        receipt = release / 'deployment-result.json'
        result.update(revision=revision.read_text().strip() if revision.is_file() else None,
                      dependencies=dependencies.read_text().splitlines() if dependencies.is_file() else None,
                      deployment_receipt=json.loads(receipt.read_text()) if receipt.is_file() else None)
    return result


def deployment_transition(before, after, receipt):
    """Recognize only an exact receipt-bound process transition, never proximity."""
    if before['boot_id'] != after['boot_id']:
        return 'HOST_RESTART'
    old, new = before['process'], after['process']
    if (old['pid'], old['start_ticks']) == (new['pid'], new['start_ticks']):
        return 'UNCHANGED'
    # Older receipts do not bind start ticks/invocations and cannot establish this.
    expected = dict(old_pid=old['pid'], pid=new['pid'], old_start_ticks=old['start_ticks'],
                    start_ticks=new['start_ticks'], old_invocation_id=before['invocation_id'],
                    invocation_id=after['invocation_id'], boot_id=after['boot_id'])
    if (receipt is not None and receipt.get('event') == 'RUNTIME_DEPLOYED'
            and receipt.get('commit') == new.get('revision')
            and all(receipt.get(key) == value for key, value in expected.items())):
        return 'PLANNED_DEPLOYMENT'
    return 'UNATTRIBUTED_PROCESS_CHANGE'


def snapshot(*, release_bases=(), proc=Path('/proc')):
    services = {}
    for app, unit in UNITS.items():
        properties = unit_properties(unit)
        pid = int(properties.get('MainPID', 0))
        services[app] = dict(unit=unit, properties=properties,
                             process=process_identity(pid, proc) if pid else None)
    return dict(schema_version=1, sampled_at_utc=datetime.now(UTC).isoformat(),
                boot_id=proc.joinpath('sys/kernel/random/boot_id').read_text().strip(),
                services=services, releases={str(base): release_inventory(base) for base in release_bases},
                filesystem=filesystem_metrics())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--release-base', action='append', default=[])
    args = parser.parse_args()
    print(json.dumps(snapshot(release_bases=args.release_base), sort_keys=True))


if __name__ == '__main__':
    main()
