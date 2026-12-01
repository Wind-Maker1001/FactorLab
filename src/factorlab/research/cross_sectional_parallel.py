"""Bounded spawn workers sharing immutable replay inputs through NPY mappings."""
from concurrent.futures import FIRST_COMPLETED, wait
import json
import os
from pathlib import Path
import time

import numpy as np
import pandas as pd

from factorlab.compute.parallel import create_process_pool

_INPUTS = None
_INPUT_ROOT = None


def stage_inputs(root, bars, funding, rules, definition):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=False)
    symbols = list(bars)
    np.save(root/'index.npy', bars[symbols[0]].index.as_unit('ns').asi8, allow_pickle=False)
    for symbol in symbols:
        np.save(root/(symbol+'-bars.npy'), bars[symbol].to_numpy(dtype=float), allow_pickle=False)
        events = funding[symbol]
        np.save(root/(symbol+'-funding-time.npy'), pd.DatetimeIndex(events.timestamp).as_unit('ns').asi8, allow_pickle=False)
        np.save(root/(symbol+'-funding-values.npy'), events[['rate', 'mark']].to_numpy(dtype=float), allow_pickle=False)
    metadata = dict(symbols=symbols, columns=list(bars[symbols[0]].columns), rules=rules, definition=definition)
    (root/'metadata.json').write_text(json.dumps(metadata), encoding='utf-8')


def _load_inputs(root):
    global _INPUT_ROOT, _INPUTS
    root = str(root)
    if _INPUT_ROOT == root:
        return _INPUTS
    directory = Path(root)
    metadata = json.loads((directory/'metadata.json').read_text(encoding='utf-8'))
    index = pd.to_datetime(np.load(directory/'index.npy', mmap_mode='r'), utc=True)
    bars, funding = {}, {}
    for symbol in metadata['symbols']:
        bars[symbol] = pd.DataFrame(np.load(directory/(symbol+'-bars.npy'), mmap_mode='r'),
                                    index=index, columns=metadata['columns'], copy=False)
        times = pd.to_datetime(np.load(directory/(symbol+'-funding-time.npy'), mmap_mode='r'), utc=True)
        values = np.load(directory/(symbol+'-funding-values.npy'), mmap_mode='r')
        funding[symbol] = pd.DataFrame(dict(timestamp=times, rate=values[:, 0], mark=values[:, 1]), copy=False)
    _INPUT_ROOT = root
    _INPUTS = bars, funding, metadata['rules'], metadata['definition']
    return _INPUTS


def replay_task(task):
    from factorlab.research.cross_sectional_economics import economic_summary, replay_window
    started = time.perf_counter()
    bars, funding, rules, definition = _load_inputs(task['input_root'])
    loading = time.perf_counter()-started
    symbols = list(bars)
    target_root = Path(task['target_root'])
    index = pd.to_datetime(np.load(target_root/'index.npy', mmap_mode='r'), utc=True)
    target = pd.DataFrame(np.load(target_root/(task['target_key']+'.npy'), mmap_mode='r'),
                          index=index, columns=symbols, copy=False)
    started = time.perf_counter()
    level = task.get('output_level', 'full' if task.get('capture') else 'summary')
    result = replay_window(bars, funding, rules, target, task['window'], definition, task['case'],
                           output_level=level)
    replay_seconds = time.perf_counter()-started
    if task.get('capture'):
        from dataclasses import asdict, is_dataclass
        from factorlab.research.cross_sectional_economics import save_replay, save_standard_replay
        capture = Path(task['capture'])
        if level == 'standard':
            save_standard_replay(capture, result)
        else:
            save_replay(capture, result)
            (capture/'audit.json').write_text(json.dumps(result['audit'],
                default=lambda value: asdict(value) if is_dataclass(value) else str(value)), encoding='utf-8')
            target.to_parquet(capture/'targets.parquet')
    return dict(summary=economic_summary(result), research_summary=result['summary'],
        output_policy=result['output_policy'],
        identity=dict(target_key=task['target_key'], window=task['window'], case=task['case']),
        timing=dict(load_seconds=loading, replay_seconds=replay_seconds, pid=os.getpid()))


def bounded_results(tasks, workers):
    """At most 2*workers futures, with the caller owning all result commits."""
    iterator = iter(tasks)
    with create_process_pool(workers) as pool:
        pending = {}
        def submit():
            task = next(iterator, None)
            if task is not None:
                pending[pool.submit(replay_task, task)] = task
                return True
            return False
        for _ in range(2*workers):
            if not submit():
                break
        while pending:
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                task = pending.pop(future)
                result = future.result()
                yield task, result
                submit()
