# Installed research acceptance

The installed validation environments are CPython 3.13.9 and 3.14.0, Windows
AMD64. `accept_fixed_income.py` invokes installed CLI modules with `-I`, using a
working directory under the external acceptance directory, not the source tree.
The full source commit and installed package location are in each JSON receipt.

The tested path includes capabilities, describe, validate, plan, local execution,
Tracker results, individual results and reproduction metadata. Two independent
worker processes run the controlled scenario study and existing-data qualification
audit. Both return SUCCEEDED while retaining CONTROLLED and DATA_LIMITED financial
qualifications respectively. The qualification task has no risk metrics; the
controlled task retains negative scenario P&L in Tracker.

Both interpreters passed final installed acceptance at implementation commit
`0906c7d71a8f37cdc4688c2b2bf79b78c8dbe43e`, including the zero-discount-time
YTM rejection. The fixed-income suite passed all 36 tests on each interpreter.

| Measurement | CPython 3.13.9 | CPython 3.14.0 |
| --- | ---: | ---: |
| Local CLI wall time, seconds | 12.235 | 11.974 |
| Controlled computation wall time, seconds | 0.012075 | 0.014574 |
| Controlled worker peak working set, bytes | 142458880 | 137408512 |
| Qualification computation wall time, seconds | 0.001117 | 0.001252 |
| Qualification worker peak working set, bytes | 138924032 | 133595136 |

CLI timing includes process startup; worker peaks are total process measurements,
not incremental allocation. Full commands and measurements are retained in
[installed-py313.json](installed-py313.json) and
[installed-py314.json](installed-py314.json).

## Controlled study interpretation

The invented USD portfolio contains two fixed-coupon bonds and one zero, with
an all-dates payment calendar and a flat continuously-compounded 4% curve.
Settlement follows the curve date, so PV is conditional on settlement and uses
DF(payment)/DF(settlement). Node sensitivities include the settlement denominator;
a negative short-node key-rate DV01 is possible even for long-only positive
cashflows. Parallel risk remains the full conditional portfolio exposure.

No market strategy return, historical realized payment or production execution
is inferred from either task. Source qualification and numerical correctness are
separate outcomes.
