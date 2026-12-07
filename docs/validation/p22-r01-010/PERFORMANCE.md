# Performance and complexity

Measurements: Windows workstation, CPython 3.13.9, single-threaded numerical libraries, isolated benchmark subprocess per method/shape. `performance.json` records exact runtime, single-call median of three warm calls, actual batch sizes/times, lifetime peak working set/private commit and final USS. The old formula is executed unchanged, using the same Pandas compiled primitives as before.

| N | M | W | Old ms | Two-pass reference ms | Stable native ms |
|---:|---:|---:|---:|---:|---:|
|504|8|3|0.5969|142.321|0.1071|
|504|8|42|0.5722|177.231|0.1126|
|504|8|63|0.6048|188.327|0.1192|
|504|8|252|0.5411|247.124|0.0925|
|2000|8|42|1.5284|746.787|0.4507|
|2000|32|42|6.9029|3053.989|1.7845|
|8000|8|42|7.4980|3151.721|1.8034|

The native path is approximately 5.1× faster than the original at both W=42 and W=63 in the 504×8 workload. No material regression requires a different backend. Native time does not grow linearly with W: every observation is added at most twice, whereas the reference explicitly rescans each window. At large W a larger fraction of outputs are warmup NaNs, so the shorter N=504 timing is not a claim that arbitrarily larger windows make computation faster.

Startup measurement distinguishes compilation from steady-state: an empty isolated library cache took 0.8368 s to compile/load; a fresh process hitting the existing library cache took 0.0781 s. These exclude interpreter/import startup and are not described as entire process launch times. DLL staging is cleaned by the parent only after the measured subprocess exits, respecting Windows loaded-library lifetime.

Native benchmark peak working set ranged from 87.28 to 88.02 MiB, compared with 81.31 to 85.92 MiB for the old formula across these shapes. Memory measurements are isolated process lifetime peaks, not sums of RSS. Native adds the loaded library/runtime to the Python/Pandas process; kernel workspace is O(W), reused per column, plus the required N×M output and any contiguous-input conversion. It does not materialize N×M×W data or a set of Monte Carlo paths. Full records provide private commit and residency separately.

The optional compiler is research capacity, not an execution-end dependency. Without it, a warning explicitly identifies the O(NMW) centered reference and the existing `monte-carlo-native` extra needed for high-load work. Reference latency is intentionally shown rather than hidden behind the old incorrect implementation. Long-running high-load research should install that extra; the 2 vCPU/1 GiB execution-end constraint does not imply launching parallel compilation or a resident numerical service.

P14's actual 42/63-day indicator windows and eight-asset shape are preserved. Real retained-market data is used for the financial validation in `impact.json`; this microbenchmark uses seeded market-scale returns to isolate N/M/W scaling without changing the old baseline. No complete-study speedup is inferred from the microbenchmark.
