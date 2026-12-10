"""Portable, explicitly named inputs for native paired stress replay."""
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re

import pandas as pd

from factorlab.research.strategy_stress.study import StressStudy, run_stress_study, write_json
from factorlab.research.strategy_stress.adapters import FundingCarryReplayAdapter, GridReplayAdapter, IndependentReplayAdapter
from factorlab.research.strategy_stress.scenarios import Scenario, StressComponent


@dataclass(frozen=True)
class _NativeIndependentProvider:
    version: str
    omit_sndk: bool
    supported_parameters = frozenset()

    def __call__(self, market, parameters):
        if self.version == 'v69':
            from factorlab.research.external_validation.replay import NativeV69SignalAdapter
            return NativeV69SignalAdapter(market.close, market.volume, market.opening,
                market_index=market.benchmark_close, omit_sndk=self.omit_sndk)
        from factorlab.strategies.v179_v182_native import build_signal_provider
        return build_signal_provider(self.version, market.close, market.volume, market.opening,
            market_index=market.benchmark_close, omit_sndk=self.omit_sndk)


def _json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _name(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', value):
        raise ValueError('Names must be portable single path components')


def validate_inputs(inputs):
    """Return (definition, StressStudy) without loading market data, for admission."""
    spec = _json(inputs['definition'])
    if set(spec) != {'schema_version', 'qualification', 'study', 'strategies'} or spec['schema_version'] != 1:
        raise ValueError('Unsupported stress definition')
    if not isinstance(spec['qualification'], str) or not spec['qualification'].strip():
        raise ValueError('Explicit evidence qualification required')
    controls = dict(spec['study'])
    scenarios = []
    for item in controls.pop('scenarios'):
        values = dict(item)
        _name(values['name'])
        values['components'] = tuple(StressComponent(**component) for component in values.get('components', []))
        scenarios.append(Scenario(**values))
    if 'path_ids' in controls:
        controls['path_ids'] = tuple(controls['path_ids'])
    study = StressStudy(tuple(scenarios), **controls)
    if study.workers > 16:
        raise ValueError('Stress workers must be <=16')
    if not isinstance(spec['strategies'], dict) or not spec['strategies']:
        raise ValueError('Named strategies required')
    references = {'definition'}
    for names in ([scenario.name for scenario in study.scenarios], list(spec['strategies'])):
        if len({name.casefold() for name in names}) != len(names):
            raise ValueError('Case-insensitive artifact name collision')
    for name, strategy in spec['strategies'].items():
        _name(name)
        common = {'type', 'bars', 'rules', 'execution', 'annualization'}
        if strategy['type'] == 'independent':
            if set(strategy) != {'type', 'source_definition', 'data', 'version', 'annualization'}:
                raise ValueError('Independent replay requires named source definition/data and version')
            references.update((strategy['source_definition'], strategy['data']))
            source = _json(inputs[strategy['source_definition']])
            if strategy['version'] not in {'v69', 'v179', 'v182'} or strategy['version'] not in source['strategies']:
                raise ValueError('Independent version must be declared by the source definition')
        elif strategy['type'] == 'frozen_funding':
            if set(strategy) != {'type', 'panel', 'data_version', 'symbols', 'config', 'start', 'end', 'annualization'}:
                raise ValueError('Frozen funding requires a complete immutable panel and named config')
            if 'data' not in strategy['panel'] or any(
                    key != 'data' and not key.startswith('data_') for key in strategy['panel']):
                raise ValueError('Frozen funding panel requires data and explicit data_ partitions')
            panel_inputs = {key: inputs[reference] for key, reference in strategy['panel'].items()}
            from factorlab.experiments.research_tasks import version_input_root
            version_input_root(panel_inputs, strategy['data_version'], strategy['symbols'])
            references.update(strategy['panel'].values())
            references.add(strategy['config'])
            if pd.Timestamp(strategy['start']) >= pd.Timestamp(strategy['end']):
                raise ValueError('Frozen funding requires a nonempty half-open window')
        elif strategy['type'] == 'funding_carry':
            expected = common | {'weights', 'funding', 'start', 'end', 'estimand'}
            if set(strategy) != expected or strategy['estimand'] != 'fixed_intent':
                raise ValueError('Funding carry requires explicit fixed_intent and native input fields')
            if not strategy['bars'] or not isinstance(strategy['funding'], dict):
                raise ValueError('Funding carry requires named bar and funding mappings')
            references.update(strategy['bars'].values())
            references.update(strategy['funding'].values())
            references.add(strategy['weights'])
            if pd.Timestamp(strategy['start']) > pd.Timestamp(strategy['end']):
                raise ValueError('Reversed stress window')
            allowed = {'capital', 'fee_rate', 'slippage_bps', 'delay_bars', 'participation', 'fill_ratio',
                       'allow_short', 'liquidate_terminal', 'spot_symbols', 'spot_capital'}
        elif strategy['type'] == 'grid':
            expected = common | {'config'}
            if 'budget_schedule' in strategy:
                expected |= {'budget_schedule', 'seed_prices', 'estimand'}
                if strategy['estimand'] != 'fixed_schedule_execution':
                    raise ValueError('Grid budget stress requires fixed_schedule_execution estimand')
                references.update((strategy['budget_schedule'], strategy['seed_prices']))
            if set(strategy) != expected:
                raise ValueError('Grid requires config and named bars/rules')
            references.add(strategy['bars'])
            allowed = {'capital', 'fee_rate', 'slippage', 'start', 'end', 'participation',
                       'instrument_id', 'interval', 'account_id', 'scenario', 'synthetic_capacity', 'market'}
        else:
            raise ValueError('Unregistered native stress strategy')
        if strategy['type'] not in {'independent', 'frozen_funding'} and set(strategy['execution']) - allowed:
            raise ValueError('Unsupported native execution controls')
        if not isinstance(strategy['annualization'], (int, float)) or not math.isfinite(strategy['annualization']) or strategy['annualization'] <= 0:
            raise ValueError('annualization must be positive and finite')
        if strategy['type'] not in {'independent', 'frozen_funding'}:
            references.add(strategy['rules'])
    if set(inputs) != references:
        raise ValueError('Stress input closure must exactly match named references')
    for name, path in inputs.items():
        _name(name)
        if not Path(path).is_file():
            raise ValueError('Stress inputs must be files')
    return spec, study


def run_strategy_stress(inputs, output):
    spec, study = validate_inputs(inputs)
    adapters, annualization, execution_qualification = {}, {}, {}
    for name, strategy in spec['strategies'].items():
        if strategy['type'] == 'independent':
            from factorlab.experiments.strategy_workloads import load_strategy_inputs
            source, market = load_strategy_inputs(inputs[strategy['source_definition']], inputs[strategy['data']])
            window = source['window']
            adapters[name] = IndependentReplayAdapter(market, strategy['version'],
                package_dir=Path(__file__).parent, start=window['start'], end=window['end'],
                window_name=window['name'], execution=source['execution'],
                provider_factory=_NativeIndependentProvider(strategy['version'], window['default_omit_sndk']))
            annualization[name] = strategy['annualization']
            continue
        if strategy['type'] == 'frozen_funding':
            from factorlab.experiments.research_tasks import version_input_root
            from factorlab.research.cross_sectional_data import load_public_panel
            from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
            from factorlab.research.strategy_stress.frozen import FrozenFundingIntent
            root = version_input_root({key: inputs[reference] for key, reference in strategy['panel'].items()},
                                      strategy['data_version'], strategy['symbols'])
            panel = load_public_panel(root, strategy['data_version'], symbols=strategy['symbols'])
            config = _json(inputs[strategy['config']])
            start, end = strategy['start'], strategy['end']
            bars, funding, rules, qualification = prepare_execution_panel(panel, start, end)
            execution_qualification[name] = qualification
            symbols = [row['symbol'] for row in qualification if row['status'] == 'CONDITIONAL_EXECUTABLE']
            if not symbols:
                raise ValueError('Frozen funding has no conditionally executable symbols')
            portfolio, execution = config['portfolio'], config['execution']
            adapters[name] = FundingCarryReplayAdapter({s: bars[s] for s in symbols}, None,
                {s: funding[s] for s in symbols}, {s: rules[s] for s in symbols},
                start=pd.Timestamp(start), end=pd.Timestamp(end)-pd.Timedelta(hours=1),
                intent_factory=FrozenFundingIntent(panel, config),
                execution=dict(capital=portfolio['capital_usdt'], fee_rate=execution['fee_rate'],
                    slippage_bps=execution['slippage_bps'], participation=execution['participation'],
                    allow_short=True, allow_missing=True,
                    reserve_policy=dict(trigger=portfolio['reserve_trigger'], restore=portfolio['reserve_restore'])))
            annualization[name] = strategy['annualization']
            continue
        rules = _json(inputs[strategy['rules']])
        if strategy['type'] == 'funding_carry':
            adapters[name] = FundingCarryReplayAdapter(
                {symbol: pd.read_parquet(inputs[reference]) for symbol, reference in strategy['bars'].items()},
                pd.read_parquet(inputs[strategy['weights']]),
                {symbol: pd.read_parquet(inputs[reference]) for symbol, reference in strategy['funding'].items()},
                rules, start=strategy['start'], end=strategy['end'],
                execution=strategy['execution'], estimand=strategy['estimand'])
        else:
            from decimal import Decimal
            from factorlab.strategies.grid import GridConfig
            from factorlab.strategies.grid_execution import GridRules
            from factorlab.trading.contracts import Market
            adapters[name] = GridReplayAdapter(pd.read_parquet(inputs[strategy['bars']]).to_dict('records'),
                GridConfig(**strategy['config']), GridRules(**{key: Decimal(str(value)) for key, value in rules.items()}),
                execution={key: Decimal(str(value)) if key in {'capital', 'fee_rate', 'slippage', 'participation'}
                           else Market(value) if key == 'market' else value
                           for key, value in strategy['execution'].items()},
                budget_schedule=(pd.read_parquet(inputs[strategy['budget_schedule']])
                                 if 'budget_schedule' in strategy else None),
                seed_prices=(_json(inputs[strategy['seed_prices']])
                             if 'budget_schedule' in strategy else None))
        annualization[name] = strategy['annualization']
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / 'definition.json', spec)
    result = run_stress_study(adapters, study, output / 'study', annualization=annualization,
        input_identity={'named_inputs': sorted(inputs)}, qualification=spec['qualification'])
    report = dict(entry='strategy_stress', qualification=spec['qualification'],
                  execution_qualification=execution_qualification, **result)
    write_json(output / 'result.json', report)
    return report
