"""Independent numerical, performance and small-path financial covariance evidence."""
from __future__ import annotations

import argparse
from decimal import Decimal, localcontext
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
from time import perf_counter

for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[name] = '1'
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

import numpy as np
import psutil

from factorlab.compute.rolling import covariance, covariance_reference, rolling


def old_covariance(values, market, window):
    x = values + 0 * market[:, None]
    y = market[:, None] + 0 * values
    count = rolling((~np.isnan(x+y)).astype(float), window, 'sum', 0)
    with np.errstate(all='ignore'):
        return (rolling(x*y, window, 'mean') - rolling(x, window, 'mean') *
                rolling(y, window, 'mean')) * (count/(count-1))


def deleting_welford(values, market, window):
    output = np.full(values.shape, np.nan)
    for j in range(values.shape[1]):
        n, mx, my, co = 0, 0., 0., 0.
        for i, (x, y) in enumerate(zip(values[:, j], market)):
            if i >= window:
                a, b = values[i-window, j], market[i-window]
                if np.isfinite(a) and np.isfinite(b):
                    if n == 1:
                        n, mx, my, co = 0, 0., 0., 0.
                    else:
                        nx, ny = mx-(a-mx)/(n-1), my-(b-my)/(n-1)
                        co -= (a-mx)*(b-ny)
                        mx, my, n = nx, ny, n-1
            if np.isfinite(x) and np.isfinite(y):
                n += 1
                dx, dy = x-mx, y-my
                mx += dx/n
                my += dy/n
                co += dx*(y-my)
            if n == window and n > 1:
                output[i, j] = co/(n-1)
    return output


def decimal_cov(x, y):
    with localcontext() as ctx:
        ctx.prec = 120
        a = [Decimal.from_float(float(v)) for v in x]
        b = [Decimal.from_float(float(v)) for v in y]
        ma, mb = sum(a)/len(a), sum(b)/len(b)
        return float(sum((v-ma)*(w-mb) for v, w in zip(a, b))/(len(a)-1))


def numerical():
    rng = np.random.default_rng(1729)
    cases = []
    for offset, scale in ((0., .01), (1., 1e-9), (1e12, .001), (0., 1e-150), (0., 1e150)):
        y = offset + scale*rng.normal(size=504)
        x = np.column_stack((y, 2*offset-y, offset+scale*rng.normal(size=504)))
        cases.append((f'offset={offset},scale={scale}', x, y, 63))
    y = 1 + rng.normal(0, 1e-9, 20000)
    x = np.column_stack((y, y[::-1]))
    y[42], x[42] = 1e100, [-1e100, 1e100]
    cases.append(('outlier_expiration_long_history', x, y, 42))
    x = 1 + np.array([-1., 0., 1.])*1e-9
    cases.append(('original', x[:, None], x, 3))
    report = []
    for name, x, y, w in cases:
        indices = sorted(set([w-1, len(x)-1, *range(w-1, len(x), max(1, len(x)//35))]))
        if name.startswith('outlier'):
            indices += [84, 85, 125]
        truth = {(i, j): decimal_cov(x[i-w+1:i+1, j], y[i-w+1:i+1])
                 for i in indices for j in range(x.shape[1])}
        norms = {(i, j): np.sqrt(decimal_cov(x[i-w+1:i+1, j], x[i-w+1:i+1, j])) *
                 np.sqrt(decimal_cov(y[i-w+1:i+1], y[i-w+1:i+1]))
                 for i, j in truth}
        for method, fn in [('uncentered', old_covariance), ('deleting_welford', deleting_welford),
                           ('two_pass', covariance_reference), ('two_stack', covariance)]:
            # Reference only needs selected windows in the long-history experiment.
            if len(x) > 1000 and method == 'two_pass':
                actual = {key: fn(x[key[0]-w+1:key[0]+1], y[key[0]-w+1:key[0]+1], w)[-1, key[1]]
                          for key in truth}
            else:
                result = fn(x, y, w)
                actual = {key: result[key] for key in truth}
            absolute = [abs(actual[k]-v) for k, v in truth.items()]
            relative = [abs(actual[k]-v)/abs(v) for k, v in truth.items() if v != 0]
            normalized = [abs(actual[k]-v)/norms[k] for k, v in truth.items() if norms[k] != 0]
            row = dict(case=name, method=method, compared=len(truth), max_absolute_error=max(absolute),
                       max_relative_error=max(relative, default=0), max_condition_scaled_error=max(normalized, default=0))
            if name == 'original':
                row.update(expected=truth[(2, 0)], actual=float(actual[(2, 0)]))
            if method in ('two_stack', 'two_pass'):
                assert row['max_condition_scaled_error'] < 3e-13, row
            report.append(row)
    return report


def benchmark_worker(method, n, m, w):
    rng = np.random.default_rng(71)
    x, y = rng.normal(0, .01, (n, m)), rng.normal(0, .01, n)
    fn = {'uncentered': old_covariance, 'two_pass': covariance_reference, 'two_stack': covariance}[method]
    fn(x, y, w)
    single = []
    for _ in range(3):
        start = perf_counter()
        fn(x, y, w)
        single.append(perf_counter()-start)
    batch = 2 if method == 'two_pass' else 32
    start = perf_counter()
    for _ in range(batch):
        fn(x, y, w)
    elapsed = perf_counter()-start
    memory = psutil.Process().memory_info()
    return dict(method=method, n=n, m=m, window=w, single_seconds=statistics.median(single),
                batch_count=batch, batch_seconds=elapsed, batch_per_call_seconds=elapsed/batch,
                peak_working_set_bytes=getattr(memory, 'peak_wset', memory.rss),
                peak_private_commit_bytes=getattr(memory, 'peak_pagefile', None),
                private_resident_bytes=psutil.Process().memory_full_info().uss)


def performance():
    rows = []
    for n, m, w in [(504, 8, 3), (504, 8, 42), (504, 8, 63), (504, 8, 252),
                    (2000, 8, 42), (2000, 32, 42), (8000, 8, 42)]:
        for method in ('uncentered', 'two_pass', 'two_stack'):
            result = subprocess.check_output([sys.executable, __file__, '--worker', method,
                '--shape', str(n), str(m), str(w)], text=True)
            row = json.loads(result)
            rows.append(row)
            print(json.dumps(row), flush=True)
    startup = []
    for mode in ('cold', 'cached'):
        with tempfile.TemporaryDirectory() as root:
            result = subprocess.check_output([sys.executable, __file__, '--startup', mode,
                                              '--startup-root', root], text=True)
        startup.append(json.loads(result))
    return dict(rows=rows, startup=startup, memory_definition='Isolated worker lifetime peak WSS/private commit; USS at end. No summed RSS.')


def delta(a, b):
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    finite = np.isfinite(a) & np.isfinite(b)
    return dict(max_absolute=float(np.max(np.abs(a[finite]-b[finite]), initial=0)),
                different_finite=int(np.count_nonzero(a[finite] != b[finite])),
                different_missing=int(np.count_nonzero(np.isfinite(a) != np.isfinite(b))))


def impact(package):
    from factorlab.research.external_validation import monte_carlo as mc, tier2_indicators as indicators
    rng = np.random.default_rng(1729)
    cases = [('normal_returns', 100*np.cumprod(1+rng.normal(.0002, .012, (504, 8)), axis=0),
              100*np.cumprod(1+rng.normal(.0002, .01, 504))),
             ('near_constant_returns', 100*np.cumprod(1+rng.normal(.0001, 1e-10, (504, 8)), axis=0),
              100*np.cumprod(1+rng.normal(.0001, 1e-10, 504)))]
    if package:
        from benchmark_p13_01 import calibration
        data = calibration(package)
        cases.append(('retained_history_warmup', data['warmup_close'], data['warmup_sp']))
        # Same frozen calibration and one path per model; not a campaign rerun.
        for model in ('sync_mbb', 'corr_gbm'):
            captured = []
            original_simulate = mc._simulate_paired_path_strategies
            def capture(close, opening, volume, sp, **kwargs):
                captured.append((close.copy(), sp.copy()))
                return original_simulate(close, opening, volume, sp, **kwargs)
            mc._simulate_paired_path_strategies = capture
            try:
                mc._worker_simulate_chunk(dict(data, model=model, seed=1729, horizon=252,
                    path_ids=[0], fee_rate=.001, slippage_bps=0., volume_cap_ratio=.001))
            finally:
                mc._simulate_paired_path_strategies = original_simulate
            cases.extend((f'history_calibrated_{model}_{i}', c, s) for i, (c, s) in enumerate(captured))
    rows = []
    original = indicators.covariance
    try:
        for name, close, sp in cases:
            outputs = {}
            for method, fn in [('uncentered', old_covariance), ('two_pass', covariance_reference), ('two_stack', covariance)]:
                indicators.covariance = fn
                features = indicators.prepare(close, sp, list(range(8)), mc._row_quantile)
                trace = {}
                summary = mc._simulate_paired_path_strategies(close, close*.999, np.full_like(close, 1e7), sp,
                    warmup_days=252, omit_sndk=False, account_backend='native', trace=trace,
                    fee_rate=.003, slippage_bps=10., volume_cap_ratio=.0002)
                ret = np.full_like(close, np.nan)
                ret[1:] = close[1:]/close[:-1]-1
                market = np.full(len(sp), np.nan)
                market[1:] = sp[1:]/sp[:-1]-1
                cov42, cov63 = fn(ret, ret[:, 7], 42), fn(ret, market, 63)
                variance = rolling(market, 63, 'var')
                variance[variance == 0] = np.nan
                beta = np.clip(cov63/variance[:, None], -1, 4)
                variance42 = rolling(ret[:, 7], 42, 'var')
                variance42[variance42 == 0] = np.nan
                residual_volatility = np.sqrt(np.maximum(
                    rolling(ret, 42, 'var') - cov42**2/variance42[:, None], 0.))
                outputs[method] = dict(features=features, trace=trace, summary=summary,
                    cov42=cov42, cov63=cov63, beta=beta, residual_volatility=residual_volatility)
            for baseline in ('uncentered', 'two_pass'):
                a, b = outputs[baseline], outputs['two_stack']
                row = dict(case=name, baseline=baseline, cov42=delta(a['cov42'], b['cov42']),
                    cov63=delta(a['cov63'], b['cov63']), beta=delta(a['beta'], b['beta']),
                    residual_volatility=delta(a['residual_volatility'], b['residual_volatility']),
                    features={key: delta(a['features'][key], b['features'][key])
                              for key in ('residual_np', 'score42', 'high', 'rel10')}, accounts={})
                for version in a['trace']:
                    at, bt = a['trace'][version], b['trace'][version]
                    row['accounts'][version] = dict(nav=delta(at[:, 1], bt[:, 1]),
                        fills=delta(at[:, 14:22], bt[:, 14:22]), targets=delta(at[:, 30:38], bt[:, 30:38]),
                        summary_before=a['summary'][version], summary_after=b['summary'][version])
                    if baseline == 'two_pass':
                        np.testing.assert_allclose(bt, at, rtol=3e-12, atol=1e-10)
                        np.testing.assert_array_equal(np.sign(bt[:, 14:22]), np.sign(at[:, 14:22]))
                        np.testing.assert_array_equal(bt[:, 5], at[:, 5])
                rows.append(row)
    finally:
        indicators.covariance = original
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--package', type=Path)
    parser.add_argument('--worker', choices=['uncentered', 'two_pass', 'two_stack'])
    parser.add_argument('--shape', nargs=3, type=int)
    parser.add_argument('--startup', choices=['cold', 'cached'])
    parser.add_argument('--startup-root')
    parser.add_argument('--section', choices=['numerical', 'performance', 'impact'], default='numerical')
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(benchmark_worker(args.worker, *args.shape)))
        return
    if args.startup:
        from factorlab.compute.covariance_native import library
        if args.startup == 'cold':
            tempfile.tempdir = args.startup_root
        start = perf_counter()
        library()
        print(json.dumps(dict(mode=args.startup, library_seconds=perf_counter()-start)))
        return
    result = dict(python=sys.version, platform=platform.platform(), numpy=np.__version__,
                  source_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip())
    result[args.section] = {'numerical': numerical, 'performance': performance,
                            'impact': lambda: impact(args.package)}[args.section]()
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False)+'\n', encoding='utf-8')


if __name__ == '__main__':
    main()
