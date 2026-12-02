# Target-only signal import validation

## Frozen-source and order comparison

The four frozen sleeves were evaluated using archived account snapshots, original
adjusted market panels and the supplied independent signal source. No matching or
historical account engine was run. Qlib and sklearn imports were rejected during
evaluation. The shared order converter was compared against reconstructed original
orders, preserving direction, quantity, dates and sequence.

| Window | Cost case | Sleeves | Account days | Signal decisions | Orders |
| --- | --- | ---: | ---: | ---: | ---: |
| early | normal | 4 | 2,008 | 420 | 5,196 |
| development | normal | 4 | 4,032 | 836 | 7,744 |
| recent | normal | 4 | 3,008 | 628 | 7,197 |
| recent | stress | 4 | 3,008 | 628 | 6,461 |
| Total | | | 12,056 | 2,512 | 26,598 |

All comparisons passed. Maximum target-weight absolute error was
`1.1102230246251565e-16`; acceptance used the supplied `atol=rtol=2e-9`.
Ordered quantities were compared with `atol=1e-7, rtol=1e-10`; nonnumeric order
fields and row order were compared without tolerance.

The supplier's 3,140-signal evidence includes an additional combined strategy.
It is not the count of the four-sleeve validation above. Archived-account signal
parity and archived-order parity do not establish independently generated continuous
execution returns.

## Bounded history

Static examination of the four active inheritance chains found finite price
features with a maximum dependency of 252 sessions, including the signal session.
The longest dependencies are the trend parent's 252-session benchmark maximum and
the mixed parent's 252-session nonmissing-count gate. Nested rolling features were
included in this analysis. Holdings, NAV, peak and scheduling state remain separate
path-dependent inputs and cannot be reconstructed from a price window.

A preliminary 300-session comparison covered 64 decisions across all 16 groups;
maximum weight discrepancy from complete historical prefixes was about `1.16e-15`.
The 300-session strategy declaration exceeded the existing combined quote/bar
observation budget and was rejected. That declaration is not an executable release
configuration. The 252-session configuration passed all 2,512 decision-by-decision
comparisons across the 16 groups against complete historical prefixes. Maximum
bounded-versus-full weight discrepancy was `2.831068712794149e-15`, below the
`2e-9` acceptance tolerance. Orders generated from those bounded weights also
matched all 26,598 reconstructed instructions with the quantity tolerances above;
order membership, direction and sequence were unchanged.

## Runtime dependencies and closure

The frozen numerical environment is NumPy 2.4.6, pandas 3.1.0 and SciPy 1.17.1.
PyArrow 22.0.0 is used only by external research validation readers. The exercised
four-version/two-pool private closure contains 71 Python/JSON files totaling
1,572,174 bytes before archive compression. This is below the existing 4 MiB package
limit. It excludes market panels and ledgers; imported auxiliary modules are not
executed as backtests.

The native-pool constructor uses 13/4/7/14 pool members for trend/swing/quiet/mixed,
respectively, while retaining all 39 feature columns and complete 38-symbol target
mappings. Each version was compared directly with its frozen native factory at
2017-01-03, 2020-06-01 and 2025-06-02, using empty holdings and identical 252-session
inputs. All 12 representative target comparisons were exact.

## Installed packages and resource qualification

All four 252-session releases were built, installed and executed through the
ordinary isolated loader. Their 2017-01-03 orders matched the original quantities
and sequence. A fresh worker resumed each checkpoint without repeating the weekly
decision; maintenance input produced explicit zero targets. Further installed-package
checks passed with long and short holdings, volume-capped liquidation, an explicit
10-for-1 intervening split and a total-return adjustment factor of 0.5. Switching
back to the empty account reproduced its original decision and checkpoint, without
retaining the held account's maintenance state. The importer, runtime,
order conversion and package integration suite passed 60 tests.

Each archive is about 1.60 MB, the representative event is about 3.61 MB and returned
checkpoints range from 1,900 to 3,106 bytes. On the Windows validation machine,
first-decision worker execution stages took 4.62–6.86 seconds and dependency
preparation took 2.04–2.39 seconds. These are local measurements, not Azure timings.
The existing worker receipt reports no maximum RSS on Windows.

The initial 300-session build failed its declaration budget; no protocol limit was
increased. TODO: measure isolated-worker and host peaks on Linux together with the
Binance, Alpaca and management services before approving the 1 GiB coexistence
budget. Execute sleeves serially through fresh workers, not four resident workers.
