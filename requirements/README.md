# Dependency environment contracts

`pyproject.toml` extras define capability-specific wheel installation requirements. They are version ranges resolved for the selected interpreter and platform, not promises that every optional capability runs on every supported Python. The package supports Python 3.13 and 3.14; native, CUDA, supplier and neural capabilities retain their component-specific platform/toolchain requirements.

Requirements files serve different purposes and must not be merged into one universal environment:

| Surface | Intended use and platform |
|---|---|
| Wheel without extras | Lightweight core CLI and metadata interfaces; no numerical research stack implied |
| `research-portfolio` | Numerical portfolio and cross-strategy replay prerequisites; does not include skfolio methods |
| `research-skfolio` together with `research-portfolio` | skfolio-backed allocation methods and their installed distribution dependency closure; default cross-strategy methods need both |
| Other `research*`, `maintenance*`, `execution*` extras | Only the named capability; selecting one is not equivalent to installing every optional backend |
| `py313-win64-full.lock.txt`, `py314-win64*.lock.txt` | Frozen Windows x86-64 research/development closures for the named interpreter; historical versions are not updated merely to match current extra ranges |
| `alpaca-paper-linux-py313.lock.txt`, `execution-dual-linux-py313.lock.txt` | Explicit CPython 3.13 Linux execution environments for the architectures stated in their headers; intentionally exclude research/ML/plotting/CUDA |
| `ci-*.txt`, `py314-core.txt`, `dev.txt` | Existing pinned local validation/development groups and historical CI recipes; names do not restore retired CI or create current all-extra support claims |
| `execution-binance.txt`, `execution-tradfi.txt`, `cross-market.txt`, `suppliers.txt`, `scalable-compute.txt` | Named workload recipes; deployment, market access and hardware requirements remain separate from package resolution |

Compatibility extras such as `alpaca-paper`, `binance-equity` and `cross-market` remain valid install surfaces. Similar requirements do not imply identical financial or deployment capabilities. Broad lower bounds such as NumPy `>=1.26.4,<2.4` permit the resolver to choose compatible 2.x wheels on Python 3.14; a historical 1.x pin in another environment is not itself a conflict.

Cross-strategy admission derives extras from actual validated methods. Equal and minimum-variance do not require skfolio. Risk budgeting/parity, HRP and CVaR require its backend. CVXPY support follows skfolio's actual distribution requirements: skfolio 1.15.10 declares `cvxpy-base>=1.5.0` and `clarabel>=0.10.0`; the import name `cvxpy` does not imply the separately named `cvxpy` distribution must be installed.

The R09 resolver and installed-wheel evidence for its recorded environment is preserved in [audit-r09 environments](https://github.com/Wind-Maker1001/FactorLab/blob/25b3004eb7050bf23e7e52bb3f3c031349b1f118/docs/validation/audit-r09/ENVIRONMENTS.md). A Windows resolution is not Linux acceptance; an offline resolution is limited to the recorded candidate wheel set. Historical lockfiles and their original receipts remain unchanged.
