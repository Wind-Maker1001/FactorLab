"""Profile exact existing validation paths and retain a pre-optimization reference."""
import argparse
import cProfile
from dataclasses import asdict, is_dataclass
import json
from pathlib import Path
import pstats
import shutil
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
import pandas as pd

from factorlab.research.automatic import write_json
from factorlab.research.cross_sectional_checkpoint import load_completed
from factorlab.research.cross_sectional_combinations import combine_scores
from factorlab.research.cross_sectional_data import eligibility, load_public_panel
from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
from factorlab.research.cross_sectional_economics import economic_summary, replay_window, save_replay
from factorlab.research.cross_sectional_factors import forward_labels
from factorlab.research.cross_sectional_portfolios import construct_targets


def run(args):
    args.output.mkdir(parents=True, exist_ok=False)
    source = Path(__file__).resolve().parents[2]/'src/factorlab/research'
    reference = args.output/'reference-source'
    reference.mkdir()
    for name in ('cross_sectional_economics.py', 'cross_sectional_portfolios.py',
                 'multi_mechanism_execution.py', 'cross_sectional_combinations.py'):
        shutil.copyfile(source/name, reference/name)
    definition = json.loads(args.config.read_text(encoding='utf-8'))
    contract = definition['contract']
    lock = json.loads((args.factor_root/'validation-locks.json').read_text(encoding='utf-8'))[0]
    completed, fragments = load_completed(args.checkpoint/lock['fold']['id'])
    if fragments:
        raise ValueError('profiling requires a committed checkpoint boundary')
    # Select representatives in original committed order, not by returns.
    chosen = []
    for signal in dict.fromkeys(row['signal'] for row in completed.values()):
        matches = [row for row in completed.values() if row['signal'] == signal]
        chosen.append(matches[0])
        short = next((row for row in matches if 'notional_neutral' in row['candidate']), None)
        if short:
            chosen.append(short)
    chosen = chosen[:args.samples]
    write_json(args.output/'sample-manifest.json', chosen)
    timings = {}
    started = time.perf_counter()
    panel = load_public_panel(args.data)
    symbols = definition['eligible_symbols']
    all_bars, all_funding, all_rules, _ = prepare_execution_panel(panel, *contract['historical_scope'].split('/'))
    bars, funding, rules = ({s: mapping[s] for s in symbols} for mapping in (all_bars, all_funding, all_rules))
    close = panel.field('close').reindex(columns=symbols)
    returns = close.pct_change(fill_method=None)
    volatility = returns.rolling(168, min_periods=168).std()
    settings = contract['universe']
    allowed = eligibility(panel, **{key: settings[key] for key in (
        'min_history_hours', 'liquidity_hours', 'min_quote_volume', 'completeness_fraction', 'max_assets')}).reindex_like(close)
    market = returns.where(allowed).mean(axis=1)
    beta = returns.rolling(720, min_periods=720).cov(market).div(market.rolling(720, min_periods=720).var(), axis=0)
    scores = {item['score']: pd.read_parquet(args.factor_root/'scores'/(item['score']+'.parquet')).reindex(columns=symbols)
              for item in lock['factors']}
    labels = forward_labels(panel, 1).reindex(columns=symbols)
    timings['shared_preparation_seconds'] = time.perf_counter()-started
    signals = {item['id']: scores[item['score']]*item['direction'] for item in lock['factors']}
    started = time.perf_counter()
    for method in definition['combinations']:
        signals['multi-'+method], _ = combine_scores(scores, lock['factors'], lock['fold'], labels,
            method=method, alpha=contract['portfolio']['ridge_alpha'])
    timings['combinations_seconds'] = time.perf_counter()-started
    candidates = {item['id']: item for item in definition['candidates']}
    case = next(item for item in contract['cost_cases'] if item['id'] == 'base')
    rows = []
    for offset, record in enumerate(chosen):
        signal = signals[record['signal']]
        profile = cProfile.Profile()
        started = time.perf_counter()
        profile.enable()
        target = construct_targets(signal, volatility.reindex(signal.index), beta.reindex(signal.index),
                                   **candidates[record['candidate']]['parameters'])
        profile.disable()
        target_seconds = time.perf_counter()-started
        started = time.perf_counter()
        profile.enable()
        result = replay_window(bars, funding, rules, target, lock['fold']['validation'], definition, case)
        profile.disable()
        replay_seconds = time.perf_counter()-started
        summary = economic_summary(result)
        for key, value in summary.items():
            old = record[key]
            if isinstance(value, float):
                if abs(value-old) > 1e-10:
                    raise ValueError(f'reference mismatch {record["id"]}: {key}')
            elif value != old:
                raise ValueError(f'reference mismatch {record["id"]}: {key}')
        root = args.output/f'sample-{offset:02d}'
        started = time.perf_counter()
        save_replay(root, result)
        target.to_parquet(root/'targets.parquet')
        (root/'audit.json').write_text(json.dumps(result['audit'],
            default=lambda value: asdict(value) if is_dataclass(value) else str(value)), encoding='utf-8')
        serialization_seconds = time.perf_counter()-started
        profile.dump_stats(str(root/'profile.pstats'))
        stats = pstats.Stats(profile)
        functions = [dict(file=key[0], line=key[1], function=key[2], primitive_calls=value[0],
            calls=value[1], self_seconds=value[2], cumulative_seconds=value[3])
            for key, value in stats.stats.items()]
        write_json(root/'profile-functions.json', sorted(functions, key=lambda row: -row['cumulative_seconds']))
        row = dict(id=record['id'], target_seconds=target_seconds, replay_seconds=replay_seconds,
                   serialization_seconds=serialization_seconds, checkpoint_summary_equal=True)
        rows.append(row)
        print(json.dumps(row), flush=True)
    write_json(args.output/'summary.json', dict(preparation=timings, samples=rows,
        profile_instrumented=True, completed_checkpoint_records=len(completed)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('data', 'config', 'factor-root', 'checkpoint', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--samples', type=int, default=4)
    run(parser.parse_args())
