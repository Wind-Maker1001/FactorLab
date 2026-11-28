from contextlib import closing
from copy import deepcopy
from decimal import Decimal

import pytest

from factorlab.strategies.deployment import DeploymentController, DeploymentStore, OfflineAdapter
from factorlab.strategies.loader import LoadedStrategy, StrategyPackageError
from factorlab.strategies.package import candidate_package, demo_validation_candidate
import importlib.util
import json
from pathlib import Path

from factorlab.strategies.package import install_package


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('cycle_id', [None, 'reset-test'])
def test_packages_enter_then_exit_and_keep_zero_targets_after_restart(tmp_path, cycle_id):
    prepared = tmp_path / 'prepared'
    tool = load_module('prepare_p10_12_binance',
        Path(__file__).parents[2] / 'tools' / 'prepare_p10_12_binance.py')
    tool.prepare(prepared, account_id='demo-test', symbols=['DOGEUSDT', 'XRPUSDT'],
        revision='a' * 40, cycle_id=cycle_id)
    for identity, symbol, exit_after in zip(json.loads((prepared / 'packages.json').read_text()),
                                          ['DOGEUSDT', 'XRPUSDT'], [3, 5]):
        release, manifest = install_package(prepared / identity['archive'], tmp_path / 'releases')
        strategy_class = load_module('bounded_' + symbol, release / 'strategy.py').Strategy
        strategy = strategy_class()
        assert strategy.describe().schedule['interval_seconds'] == 60
        assert manifest['evidence']['champion_promotion'] is False
        state = {}
        for count in range(1, exit_after + 3):
            strategy = strategy_class()
            decision = strategy.decide({}, state)
            assert decision.targets == {symbol: Decimal('.6') if count <= exit_after else Decimal(0)}
            state = decision.state


def test_demo_admission_is_bound_replayable_and_rejected_by_default_owners(tmp_path):
    prepared, root = tmp_path / 'prepared', tmp_path / 'owner'
    root.mkdir()
    tools = Path(__file__).parents[2] / 'tools'
    load_module('prepare_demo', tools / 'prepare_p10_12_binance.py').prepare(prepared,
        account_id='demo-test', symbols=['DOGEUSDT', 'XRPUSDT'], revision='a' * 40)
    activate = load_module('activate_demo', tools / 'activate_p10_12_binance.py').activate
    assert activate(root, prepared) == activate(root, prepared)
    identity = json.loads((prepared / 'packages.json').read_text())[0]
    release, manifest = install_package(prepared / identity['archive'], root / 'strategy-releases')
    candidate = demo_validation_candidate(identity['binding'], manifest,
        expected_active=None, selection_id='bound-validation')
    for key, value in [('package_id', 'b' * 64), ('evidence', {}),
                       ('selection_id', ''), ('decision', 'PROMOTE')]:
        changed = dict(candidate, **{key: value})
        with pytest.raises(ValueError):
            candidate_package(changed, manifest)
    changed = deepcopy(candidate)
    changed['binding']['account_id'] = 'different-account'
    with pytest.raises(ValueError):
        candidate_package(changed, manifest)
    with closing(DeploymentStore(root / 'strategy-deployment.sqlite3')) as registry:
        with closing(registry.for_instance(identity['binding']['instance_id'])) as view:
            with pytest.raises(ValueError, match='simulation deployment owner'):
                view.request(manifest, candidate)
    with pytest.raises(StrategyPackageError, match='simulation execution owner'):
        LoadedStrategy.from_strategy_package(release, trusted=True)
    with closing(LoadedStrategy.from_strategy_package(release, trusted=True, demo_validation=True)) as loaded:
        assert loaded.spec.account_id == 'demo-test'
        with closing(DeploymentStore(root / 'strategy-deployment.sqlite3', demo_validation=True)) as registry:
            with closing(registry.for_instance(identity['binding']['instance_id'])) as view:
                DeploymentController(view, OfflineAdapter(), load_strategy=lambda _: loaded).step()
                assert view.snapshot()['active'] == manifest['package_id']
    with closing(DeploymentStore(root / 'strategy-deployment.sqlite3', demo_validation=True)) as registry:
        with closing(registry.for_instance(identity['binding']['instance_id'])) as view:
            assert view.snapshot()['active'] == manifest['package_id']
            assert view.pending() is None
            stale = dict(candidate, expected_active='not-active', selection_id='stale-validation')
            with pytest.raises(ValueError, match='stale promotion'):
                view.request(manifest, stale)
    assert not (root / 'portfolio.sqlite3').exists()
