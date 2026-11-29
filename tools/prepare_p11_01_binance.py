"""Build Demo-only research grids for existing funded V2 ownership bindings."""
import argparse
from dataclasses import asdict
from decimal import Decimal as D, ROUND_FLOOR
import json
from pathlib import Path

from factorlab.experiments.grid_funding_adaptive import (
    FundingSensitiveGrid, FundingPolicy, VolatilityAdaptiveGrid, VolatilityPolicy,
)
from factorlab.strategies.grid import GridConfig
from factorlab.strategies.grid_execution import GridRules
from factorlab.strategies.package import build_package, load_package
from factorlab.strategies.protocol import StrategySpecV2, V2
from factorlab.trading import Market
from factorlab.trading.storage import dumps


def prepare(directory, *, bindings, market, revision):
    directory.mkdir(parents=True)
    packages = []
    for label, binding, symbol in bindings:
        sample = market['symbols'][symbol]
        filters = {v['filterType']: v for v in sample['contract']['filters']}
        closes = [float(v['close']) for v in sample['closed_bars']]
        anchor = D(str(sample['closed_bars'][-1]['close']))
        step = D(filters['LOT_SIZE']['stepSize'])
        quantity = (D(6) / (anchor * D('1.035')) / step).to_integral_value(rounding=ROUND_FLOOR) * step
        rules = GridRules(quantity_unit=quantity, step_size=step,
            tick_size=D(filters['PRICE_FILTER']['tickSize']), min_quantity=D(filters['LOT_SIZE']['minQty']),
            min_notional=D(filters['MIN_NOTIONAL']['notional']))
        if (quantity < rules.min_quantity or quantity * anchor * D('.965') < rules.min_notional
                or quantity * anchor * D('1.035') > D(7)):
            raise ValueError('research unit cannot satisfy existing 5–7 USDT order bounds')
        config = GridConfig(lower=float(anchor*D('.99')), upper=float(anchor*D('1.01')),
            levels=1, initial_cash=10, initial_inventory=0, initial_price=float(anchor), quantity=1,
            max_inventory=1, max_cash_committed=7, breakout='pause', minimum_price=float(filters['PRICE_FILTER']['minPrice']),
            fee_bps=3, slippage_bps=2, order_ttl=100)
        common = dict(deployment_id='research-source', account_id=binding['account_id'],
            market=Market.BINANCE_USDM, instrument_id=symbol, initial_equity=D(10),
            fee_rate=D('.0003'), continuous_capacity=True)
        if label == 'funding':
            grid = FundingSensitiveGrid(config, rules, **common, funding_policy=FundingPolicy(),
                funding_events=[], use_f11_limit_exit=True)
        elif label == 'volatility':
            grid = VolatilityAdaptiveGrid(config, rules, **common,
                vol_policy=VolatilityPolicy(), warmup_closes=closes)
        else:
            raise ValueError('unsupported research family')
        data_types = ['closed_bar', 'order_event'] + (['funding_settlement'] if label == 'funding' else [])
        spec = StrategySpecV2(strategy_id=binding['strategy_id'], version='research-grid-1',
            market=Market.BINANCE_USDM.value, account_id=binding['account_id'], symbols=[symbol],
            decision_kind='orders', data=dict(data_types=data_types, history_limit=100,
                historical_observations=False), schedule=dict(kind='interval', interval_seconds=3600),
            state=dict(version='research-grid-1', migration='reset', from_versions=[]),
            capital=dict(currency='USDT', requested=D(10)),
            execution=dict(order_types=['LIMIT'], time_in_force=['GTC'], shorting=False,
                fractional_quantities=True, reduce_only=True))
        source = directory/label
        source.mkdir()
        (source/'strategy.py').write_text(
            'import json\nfrom factorlab.trading.storage import decode\n'
            'from factorlab.strategies.adaptive_grid_v2 import AdaptiveGridV2\n'
            'class Strategy(AdaptiveGridV2):\n'
            '    def __init__(self, *, lifecycle):\n'
            '        super().__init__(decode(json.loads('+repr(dumps(grid.deployment()))+')), '
            'decode(json.loads('+repr(dumps(asdict(spec)))+')), lifecycle=lifecycle == "F11_F08")\n', encoding='utf-8')
        declaration = asdict(spec)
        requirements = {key:declaration[key] for key in ('data','schedule','state','capital','execution')}
        requirements['capital'] = dict(requirements['capital'], requested='10')
        manifest = dict(schema_version=2, interface=V2, validation_scope='DEMO_ONLY',
            strategy_id=spec.strategy_id, strategy_version=spec.version, market=spec.market,
            account_id=spec.account_id, symbols=[symbol], execution_mode='orders', requirements=requirements,
            code_commit=revision, entrypoint='strategy:Strategy', files={'strategy.py':''},
            configuration=dict(lifecycle='F11_F08'), dependencies=[],
            evidence=dict(research_family=label, market_observed_at=market['observed_at'],
                warmup_closed_at=sample['closed_bars'][-1]['closed_at'],
                champion_promotion=False, research_expectancy_proven=False,
                parameter_origin='P8-R10-defaults-engineering-transfer',
                fee_model_bps=3, slippage_model_bps=2), migration='wait_flat')
        manifest = build_package(source, manifest, directory/(label+'.zip'))
        packages.append(dict(archive=label+'.zip', package_id=manifest['package_id'], binding=binding,
            research_family=label, symbol=symbol, quantity_unit=str(quantity)))
    (directory/'packages.json').write_text(json.dumps(packages,indent=2),encoding='utf-8')
    return dict(packages=len(packages), capital_applied=False, official_orders_submitted=False,
        champion_promoted=False)


def rebuild(directory, *, releases, identities, revision):
    """Repackage reviewed compute repairs without recalibrating deployed parameters."""
    directory.mkdir(parents=True)
    packages = []
    for identity in identities:
        package = releases / identity['package_id']
        original = load_package(package)
        if (original.get('validation_scope') != 'DEMO_ONLY'
                or original['configuration'] != dict(lifecycle='F11_F08')
                or original['migration'] != 'wait_flat'):
            raise ValueError('original research lifecycle package required')
        manifest = dict(original, code_commit=revision, evidence=dict(original['evidence'],
            supersedes=original['package_id'], repair='ROTATION_COMPLETED_CLOSE'))
        manifest = build_package(package, manifest, directory / identity['archive'])
        packages.append(dict(identity, package_id=manifest['package_id']))
    (directory / 'packages.json').write_text(json.dumps(packages, indent=2), encoding='utf-8')
    return dict(packages=len(packages), capital_applied=False, official_orders_submitted=False,
        champion_promoted=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory',type=Path,required=True)
    parser.add_argument('--bindings',type=Path,required=True)
    parser.add_argument('--market',type=Path,required=True)
    parser.add_argument('--revision',required=True)
    args=parser.parse_args()
    print(json.dumps(prepare(args.directory, bindings=json.loads(args.bindings.read_text()),
        market=json.loads(args.market.read_text()), revision=args.revision)))
