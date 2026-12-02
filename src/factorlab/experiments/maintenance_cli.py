"""Bounded maintenance ticks using installed, registered workflow providers."""
import argparse
from importlib.metadata import entry_points
import json
from pathlib import Path

from factorlab.experiments.maintenance import Coordinator, MaintenanceStore, Registry


def run(config, store, output, *, now=None):
    registry = Registry()
    provider = entry_points(group='factorlab.maintenance').select(name=config['provider'])
    if len(provider) != 1:
        raise ValueError('Exactly one installed maintenance provider is required')
    contract = next(iter(provider)).load()(registry, config['configuration'])
    budget = config['resources']
    coordinator = Coordinator(MaintenanceStore(store), registry, output,
                              cpu=budget['cpu'], memory_mb=budget['memory_mb'],
                              workers=budget['workers'])
    return coordinator.tick(contract, now=now, events=config.get('events', []))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['tick', 'status'])
    parser.add_argument('--config', required=True, type=Path)
    parser.add_argument('--store', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if args.action == 'status':
        result = MaintenanceStore(args.store).snapshot()
    else:
        result = run(json.loads(args.config.read_text(encoding='utf-8')), args.store, args.output)
    args.output.mkdir(parents=True, exist_ok=True)
    from factorlab._filesystem import _atomic_write_lines
    encoded = (json.dumps(result, sort_keys=True, allow_nan=False)+'\n').encode()
    _atomic_write_lines(args.output/'maintenance-status.json', [encoded])
    print(encoded.decode(), end='')


if __name__ == '__main__':
    main()
