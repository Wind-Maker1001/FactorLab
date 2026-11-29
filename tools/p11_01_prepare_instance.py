"""Prepare one bounded Paper lifecycle package through existing allocation/deployment APIs."""
import argparse
from dataclasses import asdict
from decimal import Decimal as D
import json
from pathlib import Path

from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.package import build_package, install_package
from factorlab.trading.portfolio_execution import PortfolioStore
from factorlab.trading.capital_cli import command_result


def prepare(root, configuration, source, revision):
    config = json.loads(configuration.read_text())
    owner = 'P11-01-LONG-SHORT'
    original = config['instances'][0]['binding']
    account_id = original['account_id']
    with_store = PortfolioStore(root / 'portfolio.sqlite3')
    try:
        released = command_result(with_store, account_id, 'p11-01-test-pool-100')
        returned = command_result(with_store, account_id, 'p11-01-return-surplus-80')
        if released['status'] != 'COMPLETE' or returned['status'] != 'COMPLETE':
            raise ValueError('original capital transfer commands must be complete')
        if released['data']['applied'] != D(100) or returned['data']['applied'] != D(80):
            raise ValueError('exact twenty-dollar pool required')
    finally:
        with_store.close()
    from importlib.util import spec_from_file_location, module_from_spec
    spec = spec_from_file_location('p11_example', source / 'examples/alpaca_long_short/strategy.py')
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    parameters = dict(account_id=account_id, capital='20', symbol='F')
    declaration = module.PaperLifecycle(**parameters).describe()
    data = asdict(declaration)
    requirements = {name: data[name] for name in ('data', 'schedule', 'state', 'capital', 'execution')}
    requirements['capital']['requested'] = '20'
    artifacts = root / 'p11-01'
    artifacts.mkdir(mode=0o700, exist_ok=True)
    archive = artifacts / ('lifecycle-' + revision + '.zip')
    manifest = build_package(source / 'examples/alpaca_long_short',
        dict(schema_version=2, interface='FACTORLAB_DECISION_V2', strategy_id=declaration.strategy_id,
            strategy_version='1', market=declaration.market, account_id=account_id,
            symbols=declaration.symbols, execution_mode='target_weights', requirements=requirements,
            code_commit=revision, entrypoint='strategy:PaperLifecycle', files={'strategy.py': ''},
            configuration=parameters, dependencies=[], evidence={'offline': True}, migration='wait_flat'),
        archive)
    install_package(archive, Path(config['releases']))
    binding = dict(market=declaration.market, account_id=account_id,
        strategy_id=declaration.strategy_id, instance_id=owner, allocation_id='p11-01-test-usd')
    deployments = DeploymentStore(root / 'deployments.sqlite3')
    try:
        deployments.register_instance(binding)
        view = deployments.for_instance(owner)
        try:
            pending = view.pending()
            if pending is not None and pending['new'] != manifest['package_id']:
                raise ValueError('pending test deployment belongs to a different source revision')
            if view.snapshot()['active'] != manifest['package_id'] and pending is None:
                view.request(manifest, dict(schema='FACTORLAB_CHAMPION_PROMOTION_V2', binding=binding,
                    selection_id='p11-01-bounded-execution:' + revision, decision='PROMOTE', qualified=True,
                    strictly_better=True, expected_active=None, package_id=manifest['package_id'],
                    evidence=manifest['evidence']))
        finally:
            view.close()
    finally:
        deployments.close()
    registration = dict(binding=binding, funding=dict(capital='20', initial_cash='20'))
    existing = [item for item in config['instances'] if item['binding']['instance_id'] == owner]
    if existing and existing != [registration]:
        raise ValueError('test instance registration conflict')
    if not existing:
        config['instances'].append(registration)
    limits = config.setdefault('portfolio_risk', {})
    limits.setdefault('max_gross_exposure', config['capital_policy']['budget'])
    limits.setdefault('max_margin', config['capital_policy']['budget'])
    margins = limits.setdefault('equity_margin', {})
    margins[owner] = dict(allow_short=True, max_gross_exposure='40', max_initial_margin='20',
        max_maintenance_margin='20', max_buying_power='40', long_initial_rate='.50',
        short_initial_rate='1.50', long_maintenance_rate='.30', short_maintenance_rate='.30')
    from datetime import datetime, timezone
    config.setdefault('financing', dict(currency='USD',
        activity_start=datetime.now(timezone.utc).isoformat(), lookback_days=7))
    destination = artifacts / 'instances.json'
    destination.write_text(json.dumps(config, indent=2) + '\n')
    return dict(instance_id=owner, test_capital='20', gross_limit='40',
        package_id=manifest['package_id'], configuration=str(destination),
        account_budget=config['capital_policy']['budget'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--configuration', type=Path, required=True)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--revision', required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.root, args.configuration, args.source, args.revision), indent=2))
