"""Run an offline validator under a fresh Linux cgroup v2 process-tree hard limit.

Requires root or delegated cgroup controller access. Does not alter service groups.
Arguments after -- form the validator command. The wrapper itself stays outside
its measurement group; the validator host and every descendant inherit the limit.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--cgroup-parent', type=Path, default=Path('/sys/fs/cgroup'))
    parser.add_argument('--memory-bytes', type=int, default=1024 ** 3)
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ['--'] else args.command
    if not command:
        parser.error('validator command required after --')
    parent = args.cgroup_parent
    (parent / 'cgroup.subtree_control').write_text('+memory +cpu')
    group = parent / ('factorlab-signal-resource-' + str(time.time_ns()))
    group.mkdir()
    (group / 'memory.max').write_text(str(args.memory_bytes))
    (group / 'memory.swap.max').write_text('0')
    (group / 'cpu.max').write_text('200000 100000')
    cpus = sorted(os.sched_getaffinity(0))[:2]
    if len(cpus) != 2:
        raise ValueError('two available CPUs required')

    def enter():
        os.sched_setaffinity(0, cpus)
        (group / 'cgroup.procs').write_text(str(os.getpid()))

    started = time.perf_counter()
    result = subprocess.run(command, preexec_fn=enter, check=False)
    report = dict(command=command, cgroup=str(group), cpu_affinity=cpus,
                  wall_seconds=time.perf_counter() - started, returncode=result.returncode)
    for name in ('memory.max', 'memory.swap.max', 'cpu.max', 'memory.current', 'memory.peak',
                 'memory.swap.current', 'memory.events', 'cpu.stat', 'cgroup.procs'):
        report[name] = (group / name).read_text().strip()
    args.output.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report), flush=True)
    group.rmdir()
    raise SystemExit(result.returncode)


if __name__ == '__main__':
    main()
