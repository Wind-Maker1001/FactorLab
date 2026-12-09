# AUD-F-007 — installation contracts and resolution

`requirements/README.md` distinguishes wheel extras, workload environments, development recipes and historical platform locks. Historical locks are not regenerated. The supported wheel Python range remains `>=3.13,<3.15`.

Validation uses CPython 3.14.0, Windows x86-64, a newly created environment outside the source tree, and a locally built wheel. Public-index TLS connections failed with `UNEXPECTED_EOF_WHILE_READING`; TLS verification was not disabled. Real pip dependency resolution therefore uses genuine cached distribution wheels via `--no-index --find-links`, not substituted package metadata. This demonstrates the available candidate closure, not latest-index or Linux resolution.

The source-external environment is `D:/Code/FactorLab-worktrees/_runtimes/audit-r09-installed`. Resolver reports are retained there as `portfolio-resolver.json` and `skfolio-resolver.json`; no research data is included in the wheel.

## Portfolio closure

```text
python -m pip install --no-index --find-links <wheelhouse> --report portfolio-resolver.json "<wheel>[research-portfolio]"
python -m pip check
python -I installed_acceptance.py --methods equal --output <fresh-directory>
```

The portfolio installation and `pip check` passed. Selected numerical versions are NumPy 2.3.5, pandas 2.3.3 and SciPy 1.16.3. Equal-only acceptance ran before skfolio or scikit-learn installation and completed hourly synthetic allocation with only `research-portfolio` selected. Qualification remained `CONDITIONAL_SYNTHETIC`. The imported package was under the environment's `Lib/site-packages`, not the source checkout.

The first execution exposed an unnecessary training-stack import through `hac_mean_se`; training imports were localized to `make_runner`, and source-external equal-only execution then passed. Missing-dependency historical research states were not rewritten.

## Solver closure

The actual skfolio distribution requirements, rather than an assumed requirement for the distribution named `cvxpy`, determine the closure. Resolution of skfolio 1.15.10 selects `cvxpy-base>=1.5.0` and `clarabel>=0.10.0`. Initial offline attempts exposed absent cached candidates for sparsediffpy and cloudpickle; these were added from genuine cached wheels before the next resolution.

Installation and `pip check` passed. Selected versions include skfolio 1.15.10, scikit-learn 1.7.2, cvxpy-base 1.9.4, clarabel 0.11.1, sparsediffpy 0.10.0, qdldl 0.1.9.post1, joblib 1.6.0 and cloudpickle 3.1.3.

```text
python -m pip install --no-index --find-links <wheelhouse> --report skfolio-resolver.json "<wheel>[research-skfolio]"
python -m pip check
python -I installed_acceptance.py --methods default --output <fresh-directory>
```

All five omitted-default methods completed: equal, minimum_variance, risk_parity, hrp and cvar. The study retained hourly return-period metadata and `CONDITIONAL_SYNTHETIC` qualification. Environment validation checked the installed skfolio distribution's active requirement specifiers successfully.

## Final installed summary check

The final rebuilt wheel (`sha256: 2d1d0bfd0da9bdffe8bd3c11325919ce8b5bb68167ad06c4ad7d7a905078f94d`) was reinstalled outside the source tree. `python -I summary_acceptance.py` passed with report/study details exceeding 256 KiB: bounded summary verification, retained confidence interval, explicit `detail_verification=NOT_VERIFIED`, and rejection after compact-summary checksum tampering.
