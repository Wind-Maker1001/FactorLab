"""Release reachability for deployment callers holding their existing operator lock."""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess


# Includes Python .pth files, pyvenv.cfg and systemd command/environment paths.
ABSOLUTE_PATH = re.compile(r'(?:[A-Za-z]:)?/[^\s\x00\"\'<>;{}=,:]+')


def referenced_paths(text):
    """Extract absolute POSIX paths from deployment configuration, not credentials."""
    return [Path(match.group()) for match in ABSOLUTE_PATH.finditer(text)]


def deployment_references(roots, *, states, rollback=(), proc=Path('/proc')):
    """Collect effective service, process and persisted runtime references on Linux.

    ``states`` contains (market, state root) pairs for every account using the
    release roots. Missing historical runtime-path mappings reject cleanup.
    """
    from factorlab.strategies.runtime_migration import runtime_references

    references = {Path(path): 'explicit rollback' for path in rollback}
    for root in roots:
        base = Path(root).parent
        current = base / 'current'
        if current.is_symlink():
            references[current] = 'current release'
        previous = base / 'previous-release'
        if previous.is_file():
            references[Path(previous.read_text().strip())] = 'previous release'
    for market, state in states:
        inventory = runtime_references(Path(state), market=market)
        if inventory['unresolved_runtime_sha256']:
            raise ValueError('runtime references lack persisted paths: ' +
                             ', '.join(inventory['unresolved_runtime_sha256']))
        for path in inventory['paths']:
            references[Path(path)] = f'{market} instance/migration/recovery reference'
    units = set()
    for command in (
            ['systemctl', 'list-unit-files', 'factorlab*.service', '--no-legend', '--no-pager'],
            ['systemctl', 'list-units', '--all', 'factorlab*.service', '--plain', '--no-legend', '--no-pager']):
        for line in subprocess.check_output(command, text=True).splitlines():
            name = line.split()[0]
            if not name.endswith('@.service'):
                units.add(name)
    if units:
        configuration = subprocess.check_output(['systemctl', 'show', *sorted(units),
            '--property=ExecStart,ExecStartPre,ExecStartPost,ExecStop,ExecStopPost,ExecCondition,Environment,WorkingDirectory'],
            text=True)
        for path in referenced_paths(configuration):
            references[path] = 'effective systemd service configuration'
    for process in proc.iterdir():
        if not process.name.isdecimal():
            continue
        try:
            for name in ('exe', 'cwd'):
                references[process.joinpath(name).resolve(strict=True)] = f'process {process.name} {name}'
            for name in ('cmdline', 'environ', 'maps'):
                for path in referenced_paths(os.fsdecode(process.joinpath(name).read_bytes())):
                    references[path] = f'process {process.name} {name}'
            for descriptor in process.joinpath('fd').iterdir():
                target = os.readlink(descriptor)
                if os.name == 'nt':
                    target = target.removeprefix('\\\\?\\')
                if Path(target).is_absolute():
                    references[Path(target.removesuffix(' (deleted)'))] = f'process {process.name} open file'
        except (FileNotFoundError, ProcessLookupError):
            # A task can exit during a read-only proc snapshot.
            continue
    return references


def release_plan(roots, references):
    """Keep explicit references and their symlink/venv dependencies to a fixed point.

    ``references`` maps absolute paths to diagnostic reasons. The caller supplies
    current/rollback, service/process, instance and migration/recovery references
    from the same locked deployment snapshot. This function never chooses a
    financial-state, package or backup retention policy.
    """
    roots = [Path(root).resolve(strict=True) for root in roots]
    if len(set(roots)) != len(roots) or any(
            left in right.parents for left in roots for right in roots if left != right):
        raise ValueError('release roots must be distinct and non-overlapping')
    releases = {}
    for root in roots:
        for child in sorted(root.iterdir()):
            if child.is_symlink():
                raise ValueError(f'release entry must not be a symlink: {child}')
            if child.is_dir():
                releases[child] = set()

    def mark(path, reason):
        path = Path(path)
        if not path.is_absolute():
            raise ValueError(f'release reference must be absolute: {path}')
        found = []
        # Every intermediate link can belong to a distinct required release.
        candidates = [Path(os.path.abspath(path)), path.resolve()]
        seen = set()
        while candidates:
            candidate = candidates.pop()
            if candidate in seen:
                continue
            seen.add(candidate)
            for release, reasons in releases.items():
                if candidate == release or release in candidate.parents:
                    if not reasons:
                        found.append(release)
                    reasons.add(reason)
            for component in (candidate, *candidate.parents):
                if component.is_symlink():
                    target = os.readlink(component)
                    if os.name == 'nt':
                        target = target.removeprefix('\\\\?\\')
                    target = Path(os.path.abspath(component.parent / target))
                    candidates.extend((target, target.resolve()))
        return found

    pending = []
    for path, reason in references.items():
        pending.extend(mark(path, reason))
    visited = set()
    while pending:
        release = pending.pop()
        if release in visited:
            continue
        visited.add(release)
        for directory, directories, files in os.walk(release, followlinks=False):
            directory = Path(directory)
            for name in directories + files:
                item = directory / name
                if item.is_symlink():
                    target = os.readlink(item)
                    if os.name == 'nt':
                        target = target.removeprefix('\\\\?\\')
                    pending.extend(mark(item.parent / target, f'link from {item}'))
                elif name == 'pyvenv.cfg' or name.endswith('.pth'):
                    for target in referenced_paths(item.read_text(encoding='utf-8')):
                        pending.extend(mark(target, f'Python environment reference from {item}'))
    return dict(keep=[dict(path=str(path), reasons=sorted(reasons))
                      for path, reasons in releases.items() if reasons],
                remove=[str(path) for path, reasons in releases.items() if not reasons])


def prune_releases(roots, approved, *, references):
    """Re-read references under the caller's lock, then remove only approved orphans.

    ``references`` is a callable, not an earlier plan: a service, pending switch
    or rollback may have acquired a reference since the operator reviewed it.
    No deletion starts if any approved entry is now protected or unknown.
    """
    roots = list(roots)
    approved = [str(Path(path).absolute()) for path in approved]
    if len(set(approved)) != len(approved):
        raise ValueError('approved releases must be distinct')
    plan = release_plan(roots, references())
    refused = set(approved) - set(plan['remove'])
    if refused:
        raise ValueError('release is referenced or outside the release inventory: ' + ', '.join(sorted(refused)))
    filesystems = {str(Path(root).resolve()): shutil.disk_usage(root).free for root in roots}
    for path in approved:
        shutil.rmtree(path)
    return dict(removed=approved, filesystems=[dict(path=root, available_before=before,
        available_after=shutil.disk_usage(root).free) for root, before in filesystems.items()],
        keep=plan['keep'])


def main(argv=None):
    import argparse
    from contextlib import ExitStack
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--release-root', type=Path, action='append', required=True)
    parser.add_argument('--state', nargs=2, action='append', required=True, metavar=('MARKET', 'STATE_ROOT'))
    parser.add_argument('--rollback', type=Path, action='append', default=[])
    parser.add_argument('--remove', type=Path, action='append', default=[],
                        help='Explicitly approved orphan; omission produces a read-only plan')
    args = parser.parse_args(argv)
    states = sorted((market, Path(root).resolve(strict=True)) for market, root in args.state)
    if any(market not in ('binance', 'alpaca') for market, _ in states):
        parser.error('state market must be binance or alpaca')
    if len({root for _, root in states}) != len(states):
        parser.error('state roots must be distinct')

    def references():
        return deployment_references(args.release_root, states=states, rollback=args.rollback)

    if not args.remove:
        result = release_plan(args.release_root, references())
    else:
        with ExitStack() as locks:
            for market, root in states:
                if market == 'binance':
                    from factorlab.integrations.binance_futures_trading.demo_runtime import operator_lock
                    lock = operator_lock(root)
                else:
                    from factorlab.integrations.alpaca.cloud_runtime import owner_lock
                    lock = owner_lock(root)
                locks.enter_context(lock)
            from factorlab.strategies.runtime_migration import runtime_reference_lock
            for _, root in states:
                locks.enter_context(runtime_reference_lock(root))
            result = prune_releases(args.release_root, args.remove, references=references)
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == '__main__':
    main()
