# External StrategyPackage research example

From the repository root, with FactorLab and its pinned dependencies installed:

```sh
python -m examples.strategy_package_research.prepare prepare /absolute/output \
  --commit FULL_40_HEX_SOURCE_COMMIT --market us_equity \
  --capital 100000 --fee-bps 2 --lookback 3 --output-level standard
export FACTORLAB_RESEARCH_STRATEGY_ROOT=/absolute/output/releases
```

Submit `/absolute/output/manifest.json` through the existing research Runner.
The operator sets the trust-root environment variable on the execution host;
release files and Python source are not uploaded task inputs. Installed Python
is trusted executable code, not a sandboxed data format. The manifest carries
only JSON data inputs and an empty workload parameter object.

`--market china_ashare` selects two synthetic mainland stock identities instead
of IBM/ORCL. `--output-level` accepts `summary`, `standard`, or `full`. Use a fresh
output directory for each package build.

The same packaged `describe`/`decide` implementation requests bounded raw daily
bar histories and a separate causal regime feature. It allocates 40% to each
rising symbol while the regime is enabled, otherwise zero. Explicit JSON state
tracks event counts, allocation changes, and prior targets. No strategy-name
registration is needed.

All prices, volumes, reference features, identities, fees, benchmark values, and
sessions are synthetic. The weekday calendar intentionally does not represent
exchange holidays. Prices are raw currency/share, volumes shares, capital local
currency, fees basis points per side, and benchmark values dimensionless NAV.
There are no corporate actions. Calendar coverage extends beyond the final bar
for settlement. Warmup precedes the evaluation window; features are known at
the corresponding session close. Execution uses previous-close decisions at
the next open with an 80% gross cap and the market adapter's lot/settlement
rules. This is a compatibility fixture, not a trained model or a performance
claim.
