from hashlib import sha256

import pytest

from factorlab.integrations.alpaca.strategy_instances import StrategyInstances
from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.loader import StrategyPackageError
from factorlab.strategies.package import build_package, install_package
from test_alpaca_instance_runtime import Account
from test_alpaca_instance_switch import package
from test_alpaca_portfolio import NOW


def test_active_legacy_wrapper_requires_retained_runtime_without_readoption(tmp_path):
    manifest = package(tmp_path, 'legacy')
    source = tmp_path / 'source-legacy'
    wrapper = b'from factorlab.strategies.v69_runtime import V69AlpacaStrategy as Strategy\n'
    (source / 'strategy.py').write_bytes(wrapper)
    archive = tmp_path / 'legacy-wrapper.zip'
    manifest = build_package(source, manifest, archive)
    install_package(archive, tmp_path / 'releases')
    binding = dict(market='ALPACA_US_EQUITY', account_id='paper',
                   strategy_id=manifest['strategy_id'], instance_id='synthetic', allocation_id='synthetic-usd')
    deployments = DeploymentStore(tmp_path / 'deployments.sqlite3')
    deployments.register_instance(binding)
    view = deployments.for_instance('synthetic')
    evidence = dict(journal_id='synthetic-journal', source_code_sha256=sha256(wrapper).hexdigest())
    before = view.adopt_existing(manifest, {'checkpoint': {'last_week': [2026, 47]}},
        '2026-11-16', evidence, verify=lambda *args: None)
    view.close()
    deployments.close()
    account = Account()
    configuration = dict(releases=str(tmp_path / 'releases'), trusted_python=True,
        instances=[dict(binding=binding, funding=dict(capital='40', initial_cash='40'))])
    host = StrategyInstances.__new__(StrategyInstances)
    try:
        with pytest.raises(StrategyPackageError, match='retained original runtime'):
            host.__init__(tmp_path, account, configuration, clock=lambda: NOW)
        assert host.views['synthetic'].snapshot() == before
        assert host.store.allocation('paper', 'synthetic') is None
        assert not account.posts
    finally:
        host.close()
