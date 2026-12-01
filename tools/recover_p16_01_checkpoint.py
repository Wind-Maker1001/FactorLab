"""Recover the exact LONG-SHORT package under the original Alpaca owner lock."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from factorlab.integrations.alpaca.cloud_runtime import owner_lock, private_root
from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.package_recovery import lifecycle_recovery_verifier
from factorlab.trading.storage import decode
from factorlab.trading.portfolio_execution import PortfolioStore


OWNER = 'P11-01-LONG-SHORT'
WATERMARK = 'closed-bar:2026-12-01T14:36:00+00:00:60'


def require_canonical_release(configuration, replacement):
    from factorlab.strategies.package import load_package_sources
    manifest, _ = load_package_sources(replacement)
    canonical = Path(configuration['releases']).resolve(strict=True) / manifest['package_id']
    if Path(replacement).resolve(strict=True) != canonical:
        raise ValueError('replacement must be installed in the configured owner release directory')
    return manifest


def recover(root, replacement, previous_binding, replacement_binding, facts, *, configuration, apply=False):
    root = private_root(root)
    manifest = require_canonical_release(configuration, replacement)
    # Facts are supplied by the original owner's read-only reconciliation, not synthesized here.
    with owner_lock(root), closing(DeploymentStore(root / 'deployments.sqlite3', instance_id=OWNER)) as view:
        expected = view.snapshot()
        if (expected['checkpoint'] != {'events': 3, 'phase': 'LONG'}
                or expected['watermark'] != WATERMARK):
            raise ValueError('original lifecycle checkpoint/watermark required')
        old_path = root / 'strategy-releases' / expected['active']
        qualification, verify = lifecycle_recovery_verifier(old_path, replacement, previous_binding)
        with sqlite3.connect((root / 'portfolio.sqlite3').as_uri() + '?mode=ro', uri=True) as db:
            plans = [decode(json.loads(row[0])) for row in db.execute(
                'SELECT payload FROM portfolio_plans WHERE strategy=?', (OWNER,))]
        if not plans or any(plan['phase'] not in {'COMPLETE', 'ABANDONED'} for plan in plans):
            raise ValueError('original lifecycle plans must be terminal')
        with closing(PortfolioStore(root / 'portfolio.sqlite3')) as portfolio:
            account = view.binding()['account_id']
            positions = [{'symbol': symbol, 'quantity': str(quantity)}
                         for symbol, quantity in portfolio.holdings(account, OWNER).items() if quantity]
            cash = str(portfolio.cash(account, OWNER, reserve=False))
        if (positions != [{'symbol': 'F', 'quantity': '2'}] or cash != '-4.37'
                or facts['positions'] != positions or facts['sleeve_cash'] != cash):
            raise ValueError('original reconciled inventory/cash required')
        verify(view.manifest(expected['active']), manifest,
               view.binding(), replacement_binding, qualification)
        if not apply:
            return dict(qualification=qualification, expected=expected, applied=False)
        result = view.recover_compatible_package(manifest, replacement_binding, qualification,
            expected=expected, facts=facts, verify=verify)
        return dict(qualification=qualification, deployment=result, applied=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-root', type=Path, required=True)
    parser.add_argument('--replacement', type=Path, required=True)
    parser.add_argument('--instances', type=Path, required=True)
    parser.add_argument('--previous-binding', type=Path, required=True)
    parser.add_argument('--replacement-binding', type=Path, required=True)
    parser.add_argument('--reconciled-facts', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    read = lambda path: decode(json.loads(path.read_text()))
    print(json.dumps(recover(args.state_root, args.replacement, read(args.previous_binding),
                             read(args.replacement_binding), read(args.reconciled_facts),
                             configuration=json.loads(args.instances.read_text()), apply=args.apply)))


if __name__ == '__main__':
    main()
