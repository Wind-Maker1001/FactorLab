"""Run with python -m factorlab.prediction; all operations are public/read-only."""
import argparse
import json
from pathlib import Path

from .client import Client, TRANSPORTS
from .store import Store
from . import collect, kalshi, polymarket


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path('results/prediction'))
    parser.add_argument('--transport', choices=TRANSPORTS, default='urllib')
    parser.add_argument('--max-requests', type=int, default=1000)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ['metadata', 'observe', 'history', 'stream']:
        sub = commands.add_parser(name)
        sub.add_argument('--platform', choices=['polymarket', 'kalshi'], required=True)
        sub.add_argument('--limit', type=int, default=100 if name == 'metadata' else 6)
        if name == 'stream':
            sub.add_argument('--seconds', type=int, default=30)
            sub.add_argument('--reconnects', type=int, default=1)
        if name == 'metadata':
            sub.add_argument('--pages', type=int, default=10)
            sub.add_argument('--status', default='open')
            sub.add_argument('--series')
            sub.add_argument('--refresh', action='store_true', help='Start a new listing pass; retain semantic deduplication')
        elif name == 'observe':
            sub.add_argument('--rounds', type=int, default=3)
            sub.add_argument('--interval', type=float, default=10)
        else:
            sub.add_argument('--pages', type=int, default=2)
            if name == 'history':
                sub.add_argument('--trades', action='store_true', help='Use actual trade feed instead of Polymarket price samples')
    sub = commands.add_parser('export')
    sub.add_argument('destination', type=Path)
    commands.add_parser('quality')
    args = parser.parse_args()
    if any(getattr(args, name, 1) <= 0 for name in ['max_requests', 'limit', 'pages', 'rounds', 'interval']):
        parser.error('collection budgets must be positive')
    store = Store(args.root)
    try:
        with store.run({k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}):
            if args.command == 'export':
                store.export(args.destination)
            elif args.command == 'quality':
                from .quality import summarize
                print(json.dumps(summarize(store), indent=2))
            else:
                client = Client(args.root, transport=TRANSPORTS[args.transport], max_requests=args.max_requests)
                provider = (polymarket if args.platform == 'polymarket' else kalshi).Provider(client)
                if args.command == 'metadata':
                    collect.metadata(provider, store, pages=args.pages, status=args.status, limit=args.limit, series=args.series, refresh=args.refresh)
                else:
                    # One current semantic version per contract, bounded by the explicit selection limit.
                    selected = {}
                    for contract in store.records(platform=args.platform, kind='Contract'):
                        if contract['contract_id'] in selected or len(selected) < args.limit:
                            selected[contract['contract_id']] = contract
                    if args.command == 'stream':
                        from .stream import capture
                        capture(store, selected.values(), seconds=args.seconds, reconnects=args.reconnects, platform=args.platform)
                    elif args.command == 'observe':
                        collect.observe(provider, store, contracts=selected.values(), rounds=args.rounds, interval=args.interval)
                    else:
                        collect.history(provider, store, contracts=selected.values(), pages=args.pages, trades=args.trades)
    finally:
        store.close()


if __name__ == '__main__':
    main()
