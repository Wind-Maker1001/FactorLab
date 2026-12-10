"""Shared model lifecycle jobs feed independent fixed fusion consumers."""
from pathlib import Path

from factorlab.experiments.maintenance import Coordinator, MaintenanceStore, Registry
from factorlab.experiments.maintenance_models import build_contract, register, PeriodTargetsConsumer
from tests.research.test_maintenance_models import fixture_configuration, local_dispatch


def delivery_configuration(root):
    config = fixture_configuration(root, ('ridge', 'lightgbm'))
    periods = [period['period'] for period in config['periods']]
    universes = {period: [[period, symbol] for symbol in ('A', 'B', 'C')] for period in periods}
    config['ensembles'] = {}
    for method in ('score', 'zscore', 'rank'):
        name = 'fusion_' + method
        config['ensembles'][name] = dict(definition=dict(name=name, version='1',
            members=[dict(member_id=kind, weight=.5, direction=1) for kind in ('ridge', 'lightgbm')],
            method=method, minimum_members=2, minimum_security_coverage=1., minimum_cross_section=2,
            missing_policy='strict'), universes=universes, resources=dict(cpu=1, memory_mb=512))
    config['consumers'] = {}
    for name, source, top_k in (('account_a', 'ridge', 1), ('account_b', 'ridge', 2),
                                 ('account_c', 'fusion_score', 1)):
        config['consumers'][name] = dict(kind='ensemble_targets', source=source,
            root=str(Path(root) / name), periods={period: dict(signal_dates=[period],
                decisions=[dict(date=period, decision_at=period + 'T17:00:00Z')],
                rolling_definition=dict(mode='historical_replay'),
                expected_universe=[dict(date=date, symbol=symbol) for date, symbol in universes[period]],
                top_k=top_k, rebalance_every=1) for period in periods})
    config['publication_root'] = str(Path(root) / 'published')
    return config


def test_independent_fusions_and_shared_training_consumers(tmp_path, research_task_receipts):
    config = delivery_configuration(tmp_path / 'inputs')
    registry, calls = Registry(), []
    adapters = {name: PeriodTargetsConsumer(value) for name, value in config['consumers'].items()}
    register(registry, dispatch=local_dispatch(calls, research_task_receipts('a' * 40)), consumers=adapters,
             publication_root=config['publication_root'])
    result = Coordinator(MaintenanceStore(tmp_path / 'store.sqlite'), registry, tmp_path / 'jobs',
                         cpu=4, memory_mb=8192, workers=4).tick(
                             build_contract(config), now='2026-12-05T00:00:00Z')
    failed = [(row['name'], row['state'], row['reason']) for row in result['nodes'] if row['state'] != 'SUCCEEDED']
    assert not failed, failed
    assert calls.count('train') == 2
    assert calls.count('infer') == 4
    assert calls.count('fuse') == 6
    assert len(list((tmp_path / 'inputs' / 'account_a').glob('*/targets.json'))) == 2
    assert len(list((tmp_path / 'inputs' / 'account_b').glob('*/targets.json'))) == 2
