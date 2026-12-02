"""Retry the unchanged XRP package after a reproducibly successful frozen input."""
import argparse
from contextlib import closing
import json
from pathlib import Path

from factorlab.integrations.binance_futures_trading.demo_runtime import operator_lock
from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.identity import content_identity
from factorlab.strategies.loader import LoadedStrategy
from factorlab.strategies.protocol import decision_payload
from factorlab.strategies.runtime_migration import _events

OWNER = 'p10-12-binance-two-reset-20261128'
PACKAGE = '9f2b272ef0cf96a2da7aafddf95a857b7bfbfabf6830c0e27c22b4011c679c2d'


def qualify(snapshot, switch, requested, first, second):
    if (snapshot['active'] != PACKAGE or snapshot['stable'] != PACKAGE
            or switch['old'] != PACKAGE or switch['new'] != snapshot['previous']
            or switch['phase'] != 'ROLLBACK' or switch['selection'] is not None
            or switch['policy'] != 'wait_flat' or switch['boot'] != ''
            or switch['reason'] != 'WAIT_OLD_POSITIONS'):
        raise ValueError('exact unchanged XRP automatic rollback required')
    if requested != dict(old=PACKAGE, new=snapshot['previous'], failed_new=PACKAGE,
                         reason='STRATEGY_FAILED:StrategyWorkerError'):
        raise ValueError('original worker failure request required')
    if first != second or first['targets'] or first['orders'] or first['cancellations']:
        raise ValueError('repeatable execution-free frozen replay required')


def recover(root, *, apply=False):
    root = Path(root).resolve(strict=True)
    with operator_lock(root), closing(DeploymentStore(root / 'strategy-deployment.sqlite3',
                                                     demo_validation=True)) as registry:
        with closing(registry.for_instance(OWNER)) as view:
            snapshot, switch = view.snapshot(), view.pending()
            if switch is None or view.activation_callback() is not None or view.outstanding(PACKAGE):
                raise ValueError('pending rollback without callbacks or outstanding decisions required')
            requested = view.db.execute('SELECT payload FROM instance_switch_events WHERE instance_id=? '
                "AND switch_id=? AND event='ROLLBACK_REQUESTED' ORDER BY seq LIMIT 1",
                (OWNER, switch['id'])).fetchone()
            event = next(e for e in _events(root, 'binance', view, PACKAGE)
                         if view.decision(PACKAGE, e['event_id'], content_identity(e)) is None)
            results = []
            for _ in range(2):
                strategy = LoadedStrategy.from_strategy_package(root / 'strategy-releases' / PACKAGE,
                    trusted=True, demo_validation=True)
                try:
                    view._require_runtime_binding(PACKAGE, strategy.binding, view._runtime_binding(PACKAGE))
                    results.append(decision_payload(strategy.decide(event, snapshot['checkpoint'])))
                finally:
                    strategy.close()
            qualify(snapshot, switch, None if requested is None else json.loads(requested[0]), *results)
            evidence = dict(package_id=PACKAGE, event_id=event['event_id'],
                input_identity=content_identity(event), checkpoint_identity=content_identity(snapshot['checkpoint']),
                replay_identity=content_identity(results[0]), independent_worker_replays=2,
                execution_proposals=0, apply=apply)
            if apply:
                if view.snapshot() != snapshot or view.pending() != switch:
                    raise ValueError('worker retry baseline changed')
                view.transition(switch, 'FAILED', reason='P16_04_UNCHANGED_PACKAGE_FROZEN_REPLAY_RETRY',
                                evidence=evidence)
            return evidence


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-root', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    print(json.dumps(recover(args.state_root, apply=args.apply), sort_keys=True))
