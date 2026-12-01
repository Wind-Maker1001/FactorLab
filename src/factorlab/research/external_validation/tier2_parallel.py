"""Study-scoped Tier-2 mappings and bounded, path-ordered spawn execution."""
from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, wait
import json
import math
import os
from pathlib import Path
import tempfile
from time import perf_counter, process_time

import numpy as np

from factorlab.compute.parallel import create_process_pool

_INPUTS = {}
_ARRAY_FIELDS = ('warmup_close', 'warmup_open', 'warmup_vol', 'warmup_sp', 'vol_medians')


def stage_calibration(root, data):
    """Stage one immutable calibration bundle, preserving array dtypes exactly."""
    root = Path(root)
    root.mkdir()
    metadata = dict(include_sndk=data['include_sndk'], params={}, arrays=[])
    for key in _ARRAY_FIELDS:
        np.save(root / (key + '.npy'), data[key], allow_pickle=False)
    for key, value in data['params'].items():
        if isinstance(value, np.ndarray):
            np.save(root / (key + '.npy'), value, allow_pickle=False)
            metadata['arrays'].append(key)
        elif key == 'regime_pools':
            metadata['params'][key] = list(value)
            for state, indices in value.items():
                np.save(root / f'regime-{state}.npy', indices, allow_pickle=False)
        else:
            metadata['params'][key] = value
    (root / 'metadata.json').write_text(json.dumps(metadata), encoding='utf-8')


def load_calibration(root):
    """Open each study/window once per worker; the study owns file lifetime."""
    root = str(root)
    if root not in _INPUTS:
        directory = Path(root)
        metadata = json.loads((directory / 'metadata.json').read_text(encoding='utf-8'))
        params = metadata['params']
        for key in metadata['arrays']:
            params[key] = np.load(directory / (key + '.npy'), mmap_mode='r')
        params['regime_pools'] = {state: np.load(directory / f'regime-{state}.npy', mmap_mode='r')
                                  for state in params['regime_pools']}
        _INPUTS[root] = dict(params=params, include_sndk=metadata['include_sndk'],
            **{key: np.load(directory / (key + '.npy'), mmap_mode='r') for key in _ARRAY_FIELDS})
    return _INPUTS[root]


def mapped_chunk(task):
    from .monte_carlo import _worker_simulate_chunk
    received = perf_counter()
    data = load_calibration(task['input_root'])
    started, cpu = perf_counter(), process_time()
    rows = _worker_simulate_chunk(dict(data, **{k: v for k, v in task.items() if k != 'input_root'}))
    return rows, dict(pid=os.getpid(), load_seconds=started-received,
        compute_seconds=perf_counter()-started, cpu_seconds=process_time()-cpu,
        received=received, finished=perf_counter())


class Tier2StudyPool:
    """Keep mapped calibration files and a single bounded pool for a whole study."""

    def __init__(self, workers, calibrations):
        self.workers = workers
        self.calibrations = calibrations

    def __enter__(self):
        self.directory = tempfile.TemporaryDirectory(prefix='factorlab-tier2-')
        root = Path(self.directory.name)
        self.roots = {}
        try:
            for offset, (key, data) in enumerate(self.calibrations.items()):
                path = root / str(offset)
                stage_calibration(path, data)
                self.roots[key] = str(path)
            self.pool = create_process_pool(self.workers)
        except BaseException:
            self.directory.cleanup()
            raise
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            self.pool.shutdown(wait=True, cancel_futures=exc_type is not None)
        finally:
            self.directory.cleanup()

    def run(self, calibration, model, n_paths, seed, *, horizon, fee_rate=.001,
            slippage_bps=0., volume_cap_ratio=.001, chunk_size=None):
        """Return original path order regardless of completion order or worker count."""
        chunk_size = chunk_size or max(8, min(32, math.ceil(n_paths/(self.workers*8))))
        starts = iter(range(0, n_paths, chunk_size))
        output = [None] * n_paths
        pending = {}
        self.last_timings = []
        self.last_tasks = []

        def submit():
            begin = next(starts, None)
            if begin is None:
                return
            task = dict(input_root=self.roots[calibration], model=model, seed=seed,
                path_ids=range(begin, min(n_paths, begin+chunk_size)), horizon=horizon,
                fee_rate=fee_rate, slippage_bps=slippage_bps, volume_cap_ratio=volume_cap_ratio)
            self.last_tasks.append(task)
            pending[self.pool.submit(mapped_chunk, task)] = (begin, perf_counter())

        for _ in range(2*self.workers):
            submit()
        while pending:
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                begin, submitted = pending.pop(future)
                rows, timing = future.result()
                output[begin:begin+len(rows)] = rows
                timing['queue_load_seconds'] = timing['received']-submitted
                timing['return_seconds'] = perf_counter()-timing['finished']
                self.last_timings.append(timing)
                submit()
        return output
