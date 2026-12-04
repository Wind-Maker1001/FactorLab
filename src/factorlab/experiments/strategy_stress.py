"""Bounded paired research over native stress replay adapters; no production entry point."""
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from factorlab.compute.parallel import create_process_pool
from factorlab.experiments.mc_grid_tail_f03_resources import ResourceMonitor
from factorlab.metrics.robustness import RobustnessOptions, holm_adjust, mean_uncertainty
from factorlab.research.strategy_stress.evaluation import evaluate_replay, paired_comparison, break_even_cost
from factorlab.research.strategy_stress.scenarios import Scenario


@dataclass(frozen=True)
class StressStudy:
    scenarios: tuple[Scenario, ...]
    seed: int = 1909
    path_ids: tuple[int, ...] = (0,)
    workers: int = 2
    memory_mb: int = 2048
    worker_memory_mb: int = 512
    parent_memory_mb: int = 256
    repetitions: int = 199
    mean_block_length: float = 20.

    def __post_init__(self):
        names = [s.name for s in self.scenarios]
        if not names or names[0] != 'baseline' or self.scenarios[0].components:
            raise ValueError('first scenario must be the unstressed baseline')
        if len(set(names)) != len(names) or any(not n for n in names):
            raise ValueError('scenario names must be nonempty and unique')
        if any(s.seed != self.seed for s in self.scenarios):
            raise ValueError('paired scenarios must share the declared seed')
        if not self.path_ids or len(set(self.path_ids)) != len(self.path_ids):
            raise ValueError('path identities must be unique and nonempty')
        if any(type(p) is not int or p < 0 for p in self.path_ids):
            raise ValueError('path identities must be nonnegative integers')
        for value in (self.workers, self.memory_mb, self.worker_memory_mb, self.parent_memory_mb):
            if type(value) is not int or value <= 0:
                raise ValueError('resource limits must be positive integers')
        if self.parent_memory_mb + self.workers*self.worker_memory_mb > self.memory_mb:
            raise ValueError('declared workers exceed memory budget')
        if self.repetitions < 100 or not np.isfinite(self.mean_block_length) or self.mean_block_length < 1:
            raise ValueError('invalid stationary bootstrap controls')


def json_value(value):
    if isinstance(value, dict):
        return {str(k): json_value(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [json_value(v) for v in value]
    if isinstance(value, np.generic):
        return json_value(value.item())
    if isinstance(value, float) and not np.isfinite(value):
        return None
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (date, datetime, pd.Timestamp, Path)):
        return str(value)
    return value


def write_json(path, value):
    Path(path).write_text(json.dumps(json_value(value), indent=2, allow_nan=False)+'\n', encoding='utf-8')


def _run(job):
    strategy, adapter, scenario, path_id, annualization = job
    row = dict(strategy=strategy, scenario=scenario.name, path_id=path_id)
    reasons = adapter.validate_capabilities(scenario)
    if reasons:
        return row | dict(status='UNSUPPORTED', reasons=list(reasons)), None
    started = perf_counter()
    try:
        result = adapter.replay(scenario, path_id=path_id)
        if result.diagnostics.get('account_status') == 'DEFAULT':
            summary = result.diagnostics['native_summary']
            return row | dict(status='ACCOUNT_EXIT', metrics=dict(net_return=summary['net_return'],
                max_drawdown=summary['maximum_drawdown'], costs=summary['fees']+summary['slippage']),
                diagnostics=result.diagnostics, inference='UNAVAILABLE_DEFAULT_VALUATION_BOUNDARY',
                wall_seconds=perf_counter()-started), replace(result, native=None)
        metrics = evaluate_replay(result, periods_per_year=annualization)
        return row | dict(status='COMPLETED', metrics=metrics,
                          diagnostics=result.diagnostics, wall_seconds=perf_counter()-started), replace(result, native=None)
    except Exception as exc:
        # Failed research accounts stay in the declared pair and hypothesis family.
        return row | dict(status='FAILED', error_type=type(exc).__name__, reason=str(exc),
                          wall_seconds=perf_counter()-started), None


def run_stress_study(adapters, study, output, *, annualization, input_identity=None,
                     qualification='HISTORICAL_REUSE_NOT_FRESH_OOS'):
    """Replay each scenario on common inputs, retaining unsupported and failed pairs.

    ``worker_memory_mb`` is a caller-declared per-worker admission estimate, not
    an OS memory limit. Actual process-tree peak RSS is measured in the receipt.
    Each path's historical inference is separate; paths never multiply historical n.
    """
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    write_json(output/'study.json', dict(schema_version=1, **asdict(study),
        input_identity=input_identity, evidence=qualification, qualification=qualification,
        paired_randomness='seed/path/event; worker and shard excluded',
        inference_unit='historical daily slots within each paired path',
        primary='two-sided mean daily candidate-minus-baseline return',
        family_size=len(adapters)*(len(study.scenarios)-1)*len(study.path_ids),
        economic_attribution='direct booked costs plus non-additive paired counterfactual differences'))
    jobs = [(name, adapter, scenario, path_id, annualization[name])
            for name, adapter in adapters.items() for path_id in study.path_ids for scenario in study.scenarios]
    monitor = ResourceMonitor()
    results, rows = {}, []
    with monitor.measure() as resources:
        if study.workers == 1:
            outcomes = map(_run, jobs)
            _collect(outcomes, output, results, rows)
        else:
            with create_process_pool(study.workers) as pool:
                _collect(pool.map(_run, jobs, chunksize=1), output, results, rows)
        comparisons, primary = [], []
        for name in adapters:
            for path_id in study.path_ids:
                base = results.get((name, path_id, 'baseline'))
                for scenario in study.scenarios[1:]:
                    key = dict(strategy=name, path_id=path_id, scenario=scenario.name)
                    candidate = results.get((name, path_id, scenario.name))
                    if (base is None or candidate is None
                            or base.diagnostics.get('account_status') == 'DEFAULT'
                            or candidate.diagnostics.get('account_status') == 'DEFAULT'):
                        primary.append(key | dict(hac_p_value=np.nan, status='INCOMPLETE_PAIR'))
                        continue
                    options = dict(repetitions=study.repetitions, random_seed=study.seed,
                        mean_block_length=study.mean_block_length, identity=f'{name}/{path_id}/{scenario.name}')
                    comparison = paired_comparison(base.daily, candidate.daily,
                        initial_capital=base.initial_capital, periods_per_year=annualization[name],
                        bootstrap_options=options)
                    comparisons.extend(key | row for row in comparison.to_dict('records'))
                    before = evaluate_replay(base, periods_per_year=annualization[name])
                    after = evaluate_replay(candidate, periods_per_year=annualization[name])
                    comparisons.extend(key | dict(metric=metric, delta=after[metric]-before[metric],
                        bootstrap_status='NOT_APPLICABLE_EXECUTION_DIAGNOSTIC')
                        for metric in ('costs', 'turnover', 'fill_count', 'fill_rate',
                                       'risk_trigger_count', 'risk_exit_count', 'risk_exit_notional'))
                    delta = candidate.daily.net_return-base.daily.net_return
                    inference = mean_uncertainty(delta.to_numpy(), signal_dates=len(delta),
                        options=RobustnessOptions(holding_days=1, bootstrap_repetitions=study.repetitions,
                                                  random_seed=study.seed), identity=options['identity'])
                    primary.append(key | dict(hac_p_value=inference['hac_p_value'],
                        mean_daily_difference=float(delta.mean()), historical_slots=len(delta),
                        status=inference.get('status', inference.get('hac_status', 'AVAILABLE'))))
    family_size = len(primary)
    if family_size:
        adjusted = holm_adjust([p['hac_p_value'] for p in primary], family_size=family_size)
        for row, p in zip(primary, adjusted):
            row['holm_p_value'] = p
    costs = {}
    for name in adapters:
        for path_id in study.path_ids:
            sampled = []
            for row in rows:
                if row['strategy'] != name or row['path_id'] != path_id or row['status'] != 'COMPLETED':
                    continue
                scenario = next(s for s in study.scenarios if s.name == row['scenario'])
                fee = [c for c in scenario.components if c.kind == 'fees' and c.unit == 'multiplier']
                if not scenario.components or len(scenario.components) == len(fee) == 1:
                    sampled.append(dict(cost_multiplier=fee[0].value if fee else 1.,
                                        net_return=row['metrics']['net_return']))
            if sampled:
                costs[f'{name}/{path_id}'] = break_even_cost(pd.DataFrame(sampled))
    report = dict(runs=rows, comparisons=comparisons, primary_inference=primary,
        break_even_fee_multiplier=costs, resources=resources,
        resource_policy=asdict(study) | dict(scenarios=[s.to_dict() for s in study.scenarios]),
        all_required_completed=all(r['status']=='COMPLETED' for r in rows))
    write_json(output/'result.json', report)
    return json_value(report)


def _collect(outcomes, output, results, rows):
    for row, result in outcomes:
        rows.append(row)
        if result is not None:
            key = (row['strategy'], row['path_id'], row['scenario'])
            results[key] = result
            destination = output/row['strategy']/str(row['path_id'])/row['scenario']
            destination.mkdir(parents=True)
            result.daily.to_parquet(destination/'daily.parquet')
            result.fills.to_parquet(destination/'fills.parquet')
        write_json(output/'runs.json', rows)
