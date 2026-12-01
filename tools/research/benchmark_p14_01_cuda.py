"""CUDA feasibility for actual Tier-2 rolling inputs; not a financial backend."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from time import perf_counter

from benchmark_p13_01 import calibration, mc, np
from factorlab.research.external_validation.tier2_indicators import rolling, covariance

SOURCE = r'''
extern "C" __global__ void features(const double *x,const double *m,double *out,int paths,int days) {
    int index=blockDim.x*blockIdx.x+threadIdx.x;
    if(index>=paths*days*8)return;
    int asset=index%8,day=(index/8)%days,path=index/(days*8);
    double sum28=0.,sum63=0.,meanx=0.,meanm=0.;
    int valid28=0,valid63=0,validpair=0;
    for(int lag=0;lag<63&&lag<=day;++lag) {
        double v=x[(path*days+day-lag)*8+asset],b=m[path*days+day-lag];
        if(isfinite(v)) {sum63+=v;++valid63;if(lag<28){sum28+=v;++valid28;}}
        if(isfinite(v)&&isfinite(b)){meanx+=v;meanm+=b;++validpair;}
    }
    out[index*4]=valid28==28?sum28/28.:nan("");
    out[index*4+1]=valid63==63?sum63/63.:nan("");
    if(validpair==63) {
        meanx/=63.;meanm/=63.;double var=0.,cov=0.;
        for(int lag=0;lag<63;++lag){double v=x[(path*days+day-lag)*8+asset]-meanx;
            double b=m[path*days+day-lag]-meanm;var+=v*v;cov+=v*b;}
        out[index*4+2]=var/62.;out[index*4+3]=cov/62.;
    }else {out[index*4+2]=nan("");out[index*4+3]=nan("");}
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--batches', type=int, nargs='+', default=[8, 32, 128])
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    import cupy as cp
    kernel = cp.RawKernel(SOURCE, 'features', options=('--std=c++17', '--fmad=false'))
    data = calibration(args.package)
    captured = []
    original = mc._simulate_paired_path_strategies

    def capture(close, opening, volume, sp, **kwargs):
        captured.append((close, sp))
        return {}

    mc._simulate_paired_path_strategies = capture
    try:
        mc._worker_simulate_chunk(dict(data, model='sync_mbb', seed=1729, horizon=252,
            fee_rate=.001, slippage_bps=0., volume_cap_ratio=.001, path_ids=range(max(args.batches))))
    finally:
        mc._simulate_paired_path_strategies = original
    records = []
    for count in args.batches:
        x = np.stack([pair[0] for pair in captured[:count]])
        market = np.stack([pair[1] for pair in captured[:count]])
        days = x.shape[1]
        # Compile and initialize the CUDA context outside transfer/kernel measurements.
        dx, dm = cp.asarray(x), cp.asarray(market)
        dout = cp.empty((*x.shape, 4), dtype=cp.float64)
        launch = ((x.size+255)//256,), (256,), (dx, dm, dout, np.int32(count), np.int32(days))
        kernel(*launch)
        cp.cuda.Stream.null.synchronize()
        start = perf_counter()
        expected = np.stack([np.stack([rolling(a, 28, 'mean'), rolling(a, 63, 'mean'),
            rolling(a, 63, 'var'), covariance(a, b, 63)], axis=-1) for a, b in captured[:count]])
        cpu_seconds = perf_counter()-start
        for repeat in range(3):
            start = perf_counter()
            e0, e1, e2 = cp.cuda.Event(), cp.cuda.Event(), cp.cuda.Event()
            e0.record()
            dx, dm = cp.asarray(x), cp.asarray(market)
            e1.record()
            kernel(((x.size+255)//256,), (256,), (dx, dm, dout, np.int32(count), np.int32(days)))
            e2.record()
            result = cp.asnumpy(dout)
            elapsed = perf_counter()-start
            # Centered-window CUDA arithmetic is deliberately not claimed exact;
            # this experiment only determines whether further work is warranted.
            masks_equal = bool(np.array_equal(np.isnan(result), np.isnan(expected)))
            finite = np.isfinite(expected) & np.isfinite(result)
            records.append(dict(paths=count, repeat=repeat, cpu_seconds=cpu_seconds,
                h2d_seconds=cp.cuda.get_elapsed_time(e0,e1)/1000,
                kernel_seconds=cp.cuda.get_elapsed_time(e1,e2)/1000,
                d2h_and_host_seconds=elapsed-cp.cuda.get_elapsed_time(e0,e2)/1000,
                end_to_end_seconds=elapsed, nan_masks_equal=masks_equal,
                max_absolute_difference=float(np.max(np.abs(result[finite]-expected[finite]))),
                device_bytes=int(dx.nbytes+dm.nbytes+dout.nbytes)))
        del dx, dm, dout
    report = dict(device=cp.cuda.runtime.getDeviceProperties(0)['name'].decode(),
                  cupy=cp.__version__, financial_backend=False, runs=records)
    (args.output/'measurements.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
