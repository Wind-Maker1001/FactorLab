"""Admit exact installed-baseline Demo recovery repairs under the original owner lock."""
import argparse
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sys

from factorlab.integrations.binance_futures_trading.demo_runtime import operator_lock
from factorlab.strategies.confirmation_replay import terminal_confirmation
from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.deployment_receipts import decode_receipt
from factorlab.strategies.events import validate_event
from factorlab.strategies.identity import content_identity
from factorlab.strategies.package import manifest_spec
from factorlab.strategies.protocol import DecisionV2, decision_payload
from factorlab.strategies.runtime_migration import _events, require_compatible, require_drained
from factorlab.trading.storage import decode
from factorlab.strategies.loader import SOURCE_ROOT
from factorlab.strategies.runtime_migration import _PROBE, _AUDITED
import subprocess


def policy_probe(python, package, *, demo_validation, source_root):
    script = ('import sys\nsys.path.insert(0, ' + repr(str(source_root)) + ')\n'
              + _PROBE + '\nprint(json.dumps(sorted(visited)))\n')
    output = subprocess.check_output([str(python), '-I', '-B', '-c', script, str(package),
        json.dumps(_AUDITED), 'demo' if demo_validation else 'default'], text=True, timeout=300)
    result, closure = output.splitlines()
    return decode(json.loads(result)), set(json.loads(closure))


HELPER = 'factorlab.strategies.confirmation_replay'
REPAIRED = {'factorlab.strategies.decision_runtime',
            'factorlab.integrations.binance_futures_trading.demo_instance_host', HELPER}


def qualify(previous, replacement, manifest, old_closure, new_closure, transition):
    pairs = transition['source_pairs']
    if set(pairs) != REPAIRED:
        raise ValueError('exact terminal recovery source population required')
    if new_closure != old_closure | {HELPER} or HELPER in old_closure:
        raise ValueError('unsupported terminal recovery compute closure')
    normalized = deepcopy(replacement)
    for name, pair in pairs.items():
        if (previous['sources'].get(name), replacement['sources'].get(name)) != (
                pair['previous'], pair['replacement']):
            raise ValueError('unsupported terminal recovery source pair: ' + name)
        if pair['previous'] is None:
            del normalized['sources'][name]
        else:
            normalized['sources'][name] = pair['previous']
    require_compatible(previous, normalized, manifest)


def qualify_account_recovery(previous, replacement, manifest, old_closure, new_closure, transition):
    name = 'factorlab.integrations.binance_futures_trading.demo_grid_supervisor'
    pairs = transition['source_pairs']
    if set(pairs) != {name} or old_closure != new_closure:
        raise ValueError('exact account recovery source and unchanged compute closure required')
    pair = pairs[name]
    if (previous['sources'].get(name), replacement['sources'].get(name)) != (
            pair['previous'], pair['replacement']):
        raise ValueError('unsupported account recovery source pair')
    normalized = deepcopy(replacement)
    normalized['sources'][name] = pair['previous']
    require_compatible(previous, normalized, manifest)


def frozen_replays(view, package_id, events):
    """Preflight all frozen inputs before recording any equivalent confirmations."""
    spec = manifest_spec(view.manifest(package_id))
    pending = []
    for event in events:
        if event['binding'] != view.binding():
            continue
        identity = content_identity(event)
        if view.decision(package_id, event['event_id'], identity) is not None:
            continue
        validate_event(event, spec)
        confirmation = terminal_confirmation(event)
        if spec.decision_kind != 'orders' or confirmation is None:
            raise ValueError('previous runtime must drain frozen event ' + event['event_id'])
        proof = None
        for raw, in view.db.execute('SELECT result FROM instance_decisions '
                'WHERE instance_id=? AND version=? ORDER BY rowid', (view.instance_id, package_id)):
            receipt = decode_receipt(view.db, raw)
            if receipt['binding'] == event['binding'] and terminal_confirmation(receipt['event']) == confirmation:
                proof = receipt
                break
        if proof is None:
            raise ValueError('committed equivalent terminal confirmation required')
        pending.append((event, identity))
    return pending


def recoverable_rollback(view, package_id, pending):
    switch = view.pending()
    if switch is None:
        return None
    state = view.snapshot()
    if (switch['phase'] != 'ROLLBACK' or switch['selection'] is not None
            or switch['old'] != package_id or state['stable'] != package_id
            or switch['new'] != state['previous'] or switch['policy'] != 'wait_flat'
            or switch['boot'] != '' or switch['reason'] != 'WAIT_OLD_POSITIONS'):
        raise ValueError('unrelated pending deployment switch')
    requested = view.db.execute("SELECT payload FROM instance_switch_events WHERE instance_id=? "
        "AND switch_id=? AND event='ROLLBACK_REQUESTED' ORDER BY seq LIMIT 1",
        (view.instance_id, switch['id'])).fetchone()
    expected = dict(old=package_id, new=state['previous'], failed_new=package_id,
        reason='STRATEGY_FAILED:StrategyWorkerError')
    if requested is None or json.loads(requested[0]) != expected:
        raise ValueError('unproved automatic worker rollback')
    row = view.db.execute('SELECT result FROM instance_decisions WHERE instance_id=? '
        'AND version=? AND watermark=?', (view.instance_id, package_id, switch['watermark'])).fetchone()
    proof = None if row is None else decode_receipt(view.db, row[0])
    if (proof is None or proof['binding'] != view.binding()
            or terminal_confirmation(proof['event']) is None
            or not any(terminal_confirmation(event) == terminal_confirmation(proof['event'])
                       for event, _ in pending)):
        raise ValueError('automatic rollback lacks frozen terminal predecessor proof')
    return switch


def migrate(root, previous_python, transition, *, previous_source, account_recovery=False):
    root = Path(root).resolve(strict=True)
    with operator_lock(root), closing(DeploymentStore(root / 'strategy-deployment.sqlite3')) as registry:
        prepared = []
        for row in registry.instances():
            if row['binding'] is None:
                continue
            with closing(registry.for_instance(row['instance_id'])) as view:
                package_id = view.snapshot()['active']
                if package_id is None:
                    continue
                if (view.activation_callback() is not None or view.outstanding(package_id)):
                    raise ValueError('stable fully acknowledged instance required')
                manifest = view.manifest(package_id)
                package = root / 'strategy-releases' / package_id
                demo = manifest.get('validation_scope') == 'DEMO_ONLY'
                previous, old_closure = policy_probe(previous_python, package,
                    demo_validation=demo, source_root=previous_source)
                replacement, new_closure = policy_probe(sys.executable, package,
                    demo_validation=demo, source_root=SOURCE_ROOT)
                if account_recovery:
                    qualify_account_recovery(previous, replacement, manifest,
                        old_closure, new_closure, transition)
                    if view.pending() is not None:
                        raise ValueError('stable instance required for account recovery upgrade')
                    require_drained(view, package_id, _events(root, 'binance', view, package_id))
                    pending, rollback = [], None
                else:
                    qualify(previous, replacement, manifest, old_closure, new_closure, transition)
                    pending = frozen_replays(view, package_id, _events(root, 'binance', view, package_id))
                    rollback = recoverable_rollback(view, package_id, pending)
                view._require_unreplicated_decision_write()
                view._require_runtime_binding(package_id, previous['binding'], view._runtime_binding(package_id))
                prepared.append((row['instance_id'], package_id, previous, replacement, pending, rollback))
        result = []
        for owner, package_id, previous, replacement, pending, rollback in prepared:
            with closing(registry.for_instance(owner)) as view, view.atomic():
                view._require_unreplicated_decision_write()
                view._require_runtime_binding(package_id, previous['binding'], view._runtime_binding(package_id))
                if rollback is not None:
                    view.transition(rollback, 'FAILED', reason='P16_01_EQUIVALENT_TERMINAL_RECOVERY')
                for event, identity in pending:
                    snapshot = view.snapshot()
                    decision = DecisionV2('orders', state=snapshot['checkpoint'])
                    receipt = view.commit_decision(package_id, event['event_id'], identity,
                        decision_payload(decision), event=event, expected_checkpoint=snapshot['checkpoint'],
                        expected_watermark=snapshot['watermark'], model=None)
                    view.acknowledge(receipt)
                require_drained(view, package_id, _events(root, 'binance', view, package_id))
                created = view.admit_runtime_upgrade(package_id, previous['binding'], replacement['binding'])
                result.append(dict(instance_id=owner, package_id=package_id,
                    equivalent_terminal_receipts=len(pending), admission_created=created,
                    qualification=('P16_01_EXACT_ACCOUNT_RECOVERY_ORDERING' if account_recovery
                                   else 'P16_01_EXACT_TERMINAL_CONFIRMATION_RECOVERY')))
        return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-root', type=Path, required=True)
    parser.add_argument('--previous-python', type=Path, required=True)
    parser.add_argument('--transition', type=Path, required=True)
    parser.add_argument('--previous-source', type=Path, required=True)
    parser.add_argument('--account-recovery', action='store_true')
    args = parser.parse_args()
    print(json.dumps(migrate(args.state_root, args.previous_python,
        json.loads(args.transition.read_text()), previous_source=args.previous_source,
        account_recovery=args.account_recovery), sort_keys=True))
