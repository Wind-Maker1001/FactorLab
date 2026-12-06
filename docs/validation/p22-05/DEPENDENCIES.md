# Numerical-library selection and license audit

## Decision

Use existing SciPy research dependencies for Brent's bracketed scalar root solver
and NumPy for the two-asset linear match. Keep QuantLib in a separate numerical
validation environment only. Do not add ORE, QuantLib, a new research extra or any
production runtime requirement. No upstream implementation was copied or vendored.

The existing `research-portfolio` extra supplies NumPy, pandas, SciPy, psutil,
packaging and PyYAML; the registered worker validates that extra. The fixed-income
numerical module itself imports SciPy only when solving YTM and NumPy only when
solving duration matching. Discovery remains lightweight.

## Libraries and terms

| Library | Reviewed terms | Use and compatibility |
| --- | --- | --- |
| QuantLib C++ and QuantLib-SWIG | Modified BSD-style three conditions: retain source copyright/conditions/disclaimer, reproduce notices for binary redistribution, no endorsement using holder/group names. GitHub classifies the specific upstream texts as NOASSERTION; do not substitute that metadata for reading the terms. | Isolated reference only, installed QuantLib 1.40. Windows wheel `cp38-abi3-win_amd64` admits regular CPython 3.13/3.14; both environments execute the comparison script. |
| ORE / ORE-SWIG | Modified BSD-style terms with source/binary notice retention and non-endorsement. ORE extends QuantLib and adds QuantExt, data/config and analytics layers. Bundled dependencies need their own notices if redistributed. | Not selected: its broad simulation/XVA/data platform exceeds the required bullet-bond scope. PyPI open-source-risk-engine 1.8.18.0 publishes cp313 and cp314 Windows AMD64 wheels. This is published-wheel compatibility evidence, not a local execution qualification. |
| SciPy | BSD-3-Clause project license; wheel license contains additional third-party/bundled numerical-library terms. | Existing constrained version 1.16.3, requires Python >=3.11, with native cp313/cp314 Windows wheels. Used via installed distributions, not redistributed inside the FactorLab wheel. |
| NumPy / psutil | BSD-style source/binary notice retention; retain installed distribution notices. | Existing research dependencies only; exact versions and installed sizes in dependency receipts. |

QuantLib's `CashFlows` NPV/duration/convexity interfaces, regular schedules and
ActualActual(ISMA) coupons provide independent reference calculations. The project
uses explicit payment-time yield discounting, not every QuantLib street-yield
variant. References are matched for settlement exclusion, day counter,
compounding and coupon schedule. SciPy's mature Brent algorithm supplies a
bracketed convergence contract; no new custom root solver is introduced. ORE's
underlying QuantLib algorithms suffice as the numerical reference without adding
the larger engine.

## Evidence and reproduction

`dependencies-py313.json` and `dependencies-py314.json` record installed versions,
WHEEL tags, Requires-Python, measured installed bytes and PyPI publication metadata.
License summaries are deliberately truncated; upstream full texts below govern.
Published latest versions are audit observations, not dependency upgrades:
QuantLib 1.44, SciPy 1.18.1 and ORE 1.8.18.0 were returned by PyPI, while numerical
acceptance intentionally pins QuantLib 1.40 and retains SciPy <1.17.

Official sources read through GitHub's API and PyPI JSON:

- [QuantLib license](https://github.com/lballabio/QuantLib/blob/master/LICENSE.TXT)
- [QuantLib-SWIG license](https://github.com/lballabio/QuantLib-SWIG/blob/master/LICENSE.TXT)
- [QuantLib cashflows](https://github.com/lballabio/QuantLib/blob/master/ql/cashflows/cashflows.cpp)
- [ORE license](https://github.com/OpenSourceRisk/Engine/blob/master/license.txt)
- [ORE scope](https://github.com/OpenSourceRisk/Engine/blob/master/README.md)
- [ORE Python setup](https://github.com/OpenSourceRisk/Engine/blob/master/ORE-SWIG/setup.py)
- [ORE Windows installation](https://github.com/OpenSourceRisk/Engine/blob/master/ORE-SWIG/tutorials.01.install_windows.md)
- [SciPy license](https://github.com/scipy/scipy/blob/main/LICENSE.txt)
- [QuantLib PyPI metadata](https://pypi.org/pypi/QuantLib/json)
- [SciPy PyPI metadata](https://pypi.org/pypi/scipy/json)
- [ORE PyPI metadata](https://pypi.org/pypi/open-source-risk-engine/json)

No binary/source license notice is removed or relicensed. Shipping these external
libraries in a future distribution would require retaining their complete notices
and reviewing bundled components, rather than relying on this selection audit.
