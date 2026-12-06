# Professional research extensions

| Method | Decision and research condition |
|---|---|
| Quantile regression | statsmodels is already the numerical backend; add only when a frozen tail-conditional economic question requires it. It is not a substitute for correcting the present sample universe. |
| VAR/VECM | Defer until a qualified, common-calendar multivariate level series and deterministic-term/lag/cointegration-rank protocol exist. No lag search on the funding sample is introduced. |
| Cointegration/error correction | Reuse `strategies/pairs_statistics.py` for the existing two-series Engle–Granger/ADF research. An ECM would need a separately frozen long-run relation and short-run interpretation. |
| GARCH/DCC | Existing Student-t GARCH in external-validation Monte Carlo is simulation, not fitted volatility or DCC estimation. The bounded R1 uses explicitly historical realized-volatility controls; no new fitted-volatility dependency is needed. |
| Regime switching | Existing frozen market-state and robustness workflows remain authoritative. No ex-post regime selection is introduced to improve these regressions. |
| Survival/default | Credit-risk survival and default models remain P22-04. Bond pricing and term structure remain P22-05. |

Qlib's modular record workflow and TalyxTerminal's explicit as-of/revision-bound reads informed the reuse assessment. Neither a frozen read nor a reproducible input establishes historical point-in-time eligibility by itself.
