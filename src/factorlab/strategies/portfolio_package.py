"""Compose existing single-sleeve build declarations into portfolio releases."""
from copy import deepcopy
import json
from pathlib import Path

from .portfolio_configuration import portfolio_configurations
from .signal_package import build_signal_package


def build_portfolio_packages(*, sleeve_plan, destination, configuration_output,
                             account_policy=None, target_limits=None):
    """Build four portfolio variants from one shared private source closure.

    The input is the existing single-signal JSON build plan. All entries must use
    the same private entry, source closure, and market/observation declarations.
    Sleeve-specific constructor and order policies remain independent.
    """
    path = Path(sleeve_plan).resolve(strict=True)
    releases = json.loads(path.read_text(encoding='utf-8'))
    base = deepcopy(releases[0])
    common = ('input_columns', 'trade_symbols', 'symbol_mapping', 'history_limit',
              'benchmark_series', 'reference_source', 'partial_history_symbols')
    sleeves = {}
    for release in releases:
        cfg = release['configuration']
        if any(cfg.get(key) != base['configuration'].get(key) for key in common):
            raise ValueError('portfolio sleeves require shared causal input declarations')
        if any(release[key] != base[key] for key in ('private_source', 'source_files', 'signal_module', 'signal_function')):
            raise ValueError('portfolio sleeves require one explicit private source closure')
        name = cfg['branch']
        if name in sleeves:
            raise ValueError('portfolio sleeve names must be distinct')
        sleeves[name] = dict(version=cfg['version'], signal_parameters=cfg['signal_parameters'],
                             order_conversion=cfg['order_conversion'])
    variants = portfolio_configurations(sleeves=sleeves, symbols=base['configuration']['trade_symbols'],
                                        account_policy=account_policy, target_limits=target_limits)
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    records, manifests = [], []
    for variant, portfolio in variants.items():
        parameters = deepcopy(base)
        parameters['private_source'] = str(path.parent / parameters['private_source'])
        parameters['destination'] = str(destination / (variant + '.zip'))
        parameters['runtime'] = 'portfolio'
        cfg = parameters['configuration']
        cfg.update(strategy_id='shadow-portfolio', version=variant, branch='portfolio',
                   portfolio=portfolio, signal_interface='orders_callable',
                   order_conversion=dict(factory_version=208, rebalance_band=.005,
                                         positive_band=.018, volume_fraction=.001, minimum_quantity=1e-8))
        cfg.pop('signal_parameters', None)
        parameters['evidence'] = dict(parameters['evidence'], composition=variant)
        manifests.append(build_signal_package(**parameters))
        records.append(parameters)
    Path(configuration_output).write_text(json.dumps(records, indent=2), encoding='utf-8')
    return manifests
