"""Build the one-shot Demo order package against an existing funded binding."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path

from factorlab.strategies.package import build_package
from factorlab.strategies.protocol import V2
from tools.p16_order_acceptance_strategy import Acceptance


def prepare(directory, *, binding, revision, symbol, quantity, max_notional, min_notional, step_size, tick_size):
    directory.mkdir(parents=True)
    parameters = dict(account_id=binding['account_id'], strategy_id=binding['strategy_id'],
        symbol=symbol, quantity=quantity, max_notional=max_notional,
        min_notional=min_notional, step_size=step_size, tick_size=tick_size)
    declaration = Acceptance(**parameters).describe()
    source = directory / 'source'
    source.mkdir()
    implementation = Path(__file__).with_name('p16_order_acceptance_strategy.py').read_text(encoding='utf-8')
    (source / 'strategy.py').write_text(implementation + '\n\nclass Strategy(Acceptance):\n'
        '    def __init__(self):\n        super().__init__(**' + repr(parameters) + ')\n', encoding='utf-8')
    data = asdict(declaration)
    requirements = {key: data[key] for key in ('data', 'schedule', 'state', 'capital', 'execution')}
    requirements['capital'] = dict(requirements['capital'], requested='10')
    manifest = dict(schema_version=2, interface=V2, validation_scope='DEMO_ONLY',
        strategy_id=declaration.strategy_id, strategy_version='1', market=declaration.market,
        account_id=binding['account_id'], symbols=declaration.symbols, execution_mode='orders',
        requirements=requirements, code_commit=revision, entrypoint='strategy:Strategy',
        files={'strategy.py': ''}, configuration={}, dependencies=[],
        evidence={'champion_promotion': False, 'bounded_demo_acceptance': True}, migration='wait_flat')
    manifest = build_package(source, manifest, directory / 'acceptance.zip')
    (directory / 'packages.json').write_text(json.dumps([dict(archive='acceptance.zip',
        package_id=manifest['package_id'], binding=binding)], indent=2), encoding='utf-8')
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--binding', type=Path, required=True)
    parser.add_argument('--revision', required=True)
    for name in ('symbol', 'quantity', 'max-notional', 'min-notional', 'step-size', 'tick-size'):
        parser.add_argument('--' + name, required=True)
    args = vars(parser.parse_args())
    args['binding'] = json.loads(args['binding'].read_text(encoding='utf-8'))
    print(json.dumps({'package_id': prepare(**args)['package_id']}))
