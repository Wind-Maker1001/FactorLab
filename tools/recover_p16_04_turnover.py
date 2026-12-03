"""Recover the original Funding Carry cursor through an exact runtime/package transition."""
import argparse
from contextlib import ExitStack, closing
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from factorlab.integrations.binance_futures_trading.demo_history_warmup import DemoHistoryWarmup
from factorlab.integrations.binance_futures_trading.demo_runtime import journal_id, operator_lock
from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.identity import content_identity
from factorlab.strategies.loader import LoadedStrategy, SOURCE_ROOT
from factorlab.strategies.package import load_package_sources
from factorlab.strategies.package_recovery import funding_carry_recovery_verifier
from factorlab.strategies.protocol import decision_payload
from factorlab.strategies.runtime_migration import _events, require_drained
from factorlab.trading.storage import decode, encode
from tools.migrate_p16_04_runtime import (
    ASYNC_PACKAGES, BOUNDARY_PACKAGES, NULLABLE_PACKAGE,
    boundary_policy_probe, qualify, turnover_recovery_verifier)

OWNER = 'p16-04-funding-carry'
FROZEN_EVENT = 'warmup:bef1de74b1c7c6baebda2be697068aafb93e477e751d07306b5fbd82037da551'
FROZEN_INPUT = '50135bf1a580dd8189827eb6a9987c18bf0f94dbf8ef2e97d3766e1930f158bb'
CHECKPOINT = 'c7568f90e612ab4af2241984980aa9a166aa9cc0477f973e909ac52487d8f1e8'


def owner_recovery_facts(store, report):
    """Project the original Owner's reconciled account receipt onto the untouched sleeve."""
    account = report['account']
    if not account['reconciled'] or account['unknown'] or account['receipt_error']:
        raise ValueError('original Owner account reconciliation required')
    owners = dict(store.db.execute('SELECT client_id,instance_id FROM demo_order_owners'))
    if OWNER in owners.values():
        raise ValueError('original execution-free Funding Carry sleeve required')
    for raw, in store.db.execute('SELECT payload FROM demo_instance_outbox WHERE completed=0'):
        pending = decode(json.loads(raw))
        if pending['receipt']['binding']['instance_id'] == OWNER:
            raise ValueError('Funding Carry execution outbox must be drained')
    untracked = [order['client_order_id'] for order in account['open_orders']
                 if order['client_order_id'] not in owners]
    return dict(reconciled=account['reconciled'], unknown=account['unknown'],
        positions=[], orders=[], untracked_orders=untracked, pending_cancellations=[],
        account_observed_at=account['account_observed_at'],
        owner_receipt_identity=content_identity(report))


def frozen_batch(store, package_id, checkpoint):
    row = store.db.execute('SELECT start_at,end_at,cursor_at FROM demo_history_warmup '
        'WHERE instance_id=? AND package_id=?', (OWNER, package_id)).fetchone()
    if row is None or datetime.fromisoformat(row[2]) - datetime.fromisoformat(row[0]) != timedelta(hours=1320):
        raise ValueError('original 1320-hour warmup cursor required')
    batch = store.db.execute('SELECT event_id,payload FROM demo_history_warmup_batches '
        'WHERE instance_id=? AND package_id=?', (OWNER, package_id)).fetchone()
    if batch is None or batch[0] != FROZEN_EVENT or content_identity(checkpoint) != CHECKPOINT:
        raise ValueError('original failed batch and checkpoint required')
    event = decode(json.loads(batch[1]))
    if content_identity(event) != FROZEN_INPUT:
        raise ValueError('original frozen input identity changed')
    return event


def recover(root, replacement, owner_report, *, previous_python, previous_source, apply=False):
    from factorlab.trading.storage import PaperStore

    root = Path(root).resolve(strict=True)
    replacement = Path(replacement).resolve(strict=True)
    manifest, _ = load_package_sources(replacement)
    if replacement != root / 'strategy-releases' / manifest['package_id']:
        raise ValueError('canonical installed replacement release required')
    nullable = manifest['package_id'] == NULLABLE_PACKAGE
    stage = 'nullable' if nullable else 'turnover'
    with operator_lock(root), ExitStack() as stack:
        registry = stack.enter_context(closing(DeploymentStore(
            root / 'strategy-deployment.sqlite3', demo_validation=True)))
        active = dict(registry.db.execute(
            'SELECT instance_id,active FROM instance_deployment WHERE active IS NOT NULL'))
        if active != (ASYNC_PACKAGES if nullable else BOUNDARY_PACKAGES):
            raise ValueError('exact original four-instance package population required')
        views = {owner: stack.enter_context(closing(registry.for_instance(owner))) for owner in active}
        prepared = {}
        for owner, package_id in sorted(active.items()):
            view = views[owner]
            if view.activation_callback() is not None or view.outstanding(package_id):
                raise ValueError('acknowledged instance required: ' + owner)
            if owner != OWNER or nullable:
                if view.pending() is not None:
                    raise ValueError('stable original instance required: ' + owner)
                require_drained(view, package_id, _events(root, 'binance', view, package_id))
            package = root / 'strategy-releases' / package_id
            original_manifest = view.manifest(package_id)
            options = dict(demo_validation=original_manifest.get('validation_scope') == 'DEMO_ONLY')
            previous, old_closure = boundary_policy_probe(previous_python, package,
                source_root=previous_source, **options)
            candidate, new_closure = boundary_policy_probe(sys.executable, package,
                source_root=SOURCE_ROOT, **options)
            qualify(previous, candidate, original_manifest, old_closure, new_closure, stage=stage)
            view._require_runtime_binding(package_id, previous['binding'], view._runtime_binding(package_id))
            prepared[owner] = previous, candidate, old_closure, new_closure
        view = views[OWNER]
        expected, switch = view.snapshot(), view.pending()
        if nullable:
            if switch is not None or expected['stable'] != expected['active']:
                raise ValueError('stable missing-turnover package required')
        elif (switch is None or switch['phase'] != 'ROLLBACK' or switch['new'] is not None
                or switch['reason'] != 'NO_FALLBACK_PACKAGE' or expected['previous'] is not None):
            raise ValueError('original no-fallback failure required')
        account = view.binding()['account_id']
        store = stack.enter_context(closing(PaperStore(root / journal_id(account) / 'controller.sqlite3',
                                                      continuous_capacity=True)))
        if owner_report['deployment']['account_id'] != account:
            raise ValueError('original Owner account identity required')
        facts = owner_recovery_facts(store, owner_report)
        if nullable:
            progress = store.db.execute('SELECT start_at,end_at,cursor_at FROM demo_history_warmup '
                'WHERE instance_id=? AND package_id=?', (OWNER, expected['active'])).fetchone()
            if (progress is None or datetime.fromisoformat(progress[2])
                    - datetime.fromisoformat(progress[0]) != timedelta(hours=1368)):
                raise ValueError('original 1368-hour cursor required')
            raw = store.db.execute('SELECT payload FROM demo_instance_inputs '
                'WHERE instance_id=? AND package_id=? ORDER BY rowid DESC LIMIT 1',
                (OWNER, expected['active'])).fetchone()
            event = decode(json.loads(raw[0]))
            if not event['historical']:
                raise ValueError('state-only historical replay required')
        else:
            event = frozen_batch(store, expected['active'], expected['checkpoint'])
        decisions = []
        for _ in range(2):
            strategy = LoadedStrategy.from_strategy_package(replacement, trusted=True, demo_validation=True)
            try:
                binding = strategy.binding
                decisions.append(decision_payload(strategy.decide(event, expected['checkpoint'])))
            finally:
                strategy.close()
        if (decisions[0] != decisions[1] or decisions[0]['targets'] or decisions[0]['orders']
                or decisions[0]['cancellations']):
            raise ValueError('repeatable execution-free frozen input replay required')
        if nullable:
            strategy = LoadedStrategy.from_strategy_package(root / 'strategy-releases' / expected['active'],
                trusted=True, demo_validation=True)
            try:
                original_decision = decision_payload(strategy.decide(event, expected['checkpoint']))
            finally:
                strategy.close()
            if original_decision != decisions[0]:
                raise ValueError('historical nullable declaration changes computation')
        previous, candidate, old_closure, new_closure = prepared[OWNER]
        qualification, verify = funding_carry_recovery_verifier(
            root / 'strategy-releases' / expected['active'], replacement, candidate['binding'])
        registered = view._runtime_binding(expected['active'])
        view._require_runtime_binding(expected['active'], previous['binding'], registered)
        registered_binding = decode(json.loads(registered['binding']))
        verify_runtime = turnover_recovery_verifier(previous, candidate,
            view.manifest(expected['active']), old_closure, new_closure, binding,
            registered_binding=registered_binding, stage=stage)
        verify_runtime(registered_binding, binding)
        verify(view.manifest(expected['active']), manifest, view.binding(), binding, qualification)
        evidence = dict(qualification=qualification, event_id=event['event_id'],
            input_identity=content_identity(event), checkpoint_identity=content_identity(expected['checkpoint']),
            replay_identity=content_identity(decisions[0]), independent_worker_replays=2,
            previous_runtime_sha256=previous['binding']['runtime_sha256'],
            runtime_sha256=binding['runtime_sha256'], applied=apply)
        if (not facts['reconciled'] or facts['unknown'] or facts['untracked_orders']
                or facts['pending_cancellations']
                or any(order['status'] not in {'FILLED', 'CANCELED', 'REJECTED', 'EXPIRED'}
                       for order in facts['orders'])):
            raise ValueError('original Owner reconciled drained execution required')
        if apply:
            # Adopt before activation: interruption leaves the old namespace intact,
            # and retry cannot overwrite progress already present in the new namespace.
            warmup = DemoHistoryWarmup(SimpleNamespace(owner=SimpleNamespace(
                execution=SimpleNamespace(store=store))))
            warmup.preserve_compatible_progress(OWNER, expected['active'], manifest['package_id'])
            for owner in sorted(active.keys() - {OWNER}):
                old, new, _, _ = prepared[owner]
                views[owner].admit_runtime_upgrade(active[owner], old['binding'], new['binding'])
            evidence['deployment'] = view.recover_compatible_package(manifest, binding, qualification,
                expected=expected, facts=facts, verify=verify, verify_runtime=verify_runtime)
        return evidence


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-root', type=Path, required=True)
    parser.add_argument('--replacement', type=Path, required=True)
    parser.add_argument('--previous-python', type=Path, required=True)
    parser.add_argument('--previous-source', type=Path, required=True)
    parser.add_argument('--owner-report', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    report = json.loads(args.owner_report.read_text())
    print(json.dumps(encode(recover(args.state_root, args.replacement, report,
        previous_python=args.previous_python, previous_source=args.previous_source, apply=args.apply)),
        sort_keys=True))
