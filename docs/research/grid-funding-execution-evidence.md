# Grid funding, execution and temporal evidence

## Historical study identity

P7's main pair of consumed historical windows was NVDAUSDT [2026-05-14, 2026-08-12) and [2026-08-12, 2026-11-10), each 2,160 hours. Initial account 1,000 USDT; range 163.472–245.208; eight levels; orders 0.1 base; inventory cap 1; base fees/slippage 4/6 bp, stress 8/12; later-observation close-only matching; 1% volume participation; TTL 100 hours; 72 completed-hour ATR warmup. Reseeding was disabled unless explicitly enabled. Current-rule and full-collateral assumptions remain conditional. Neither window is now fresh OOS. R04B relaxed its original unresolved listing-announcement admission condition: it did execute 16 accounts; obsolete zero-account paragraphs do not describe the final study.

## Cycles versus residual inventory

R02's full-window arithmetic/geometric grids had no fills and NAV 1,000; ATR ended 995.675658 after one BUY and no SELL. Buy-and-hold ended 826.622781 (−17.337722%) with much greater exposure. Higher friction prevented ATR trading: smaller loss was inactivity, not beneficial costs. Fixed orders expired after 100h without renewal; ATR pause retained 0.1 inventory for about 2,013h.

R03 reseeding ended arithmetic 979.304460 / geometric 991.328490, each with four completed normal cycles. Arithmetic realized gross +2.990336 was overwhelmed by unrealized −23.547636. ATR exit ended 999.675606 versus pause 995.675658, shortening inventory duration 2,013→7h; the exit itself lost money. Exposure was not matched.

R04B base arithmetic net +8.911795 comprised +0.940091 cycle and +7.971704 residual; stress cycles lost −0.285034 despite total +7.607336. Geometric base net +4.949997 comprised +5.115978 cycle / −0.165981 residual; stress net +4.630056 / cycles +4.818029. Base B-ATR/D-ATR net +1.550942/+0.965285, stress +0.846686/+0.582753. D-ATR had much lower exposure, not demonstrated risk-adjusted alpha. Four-process reproduction matched serial exactly and took 511.008476s versus 1081.768s (2.1169×).

## Funding changes the economic conclusion

R05's historical-holdings overlay used 279 observed settlements (278 Regular, one Special), all with historical settlement marks. Funding income is `−signed base quantity × mark × signed rate`. It did not feed cash or decisions back into the original accounts.

| Strategy | Base funding-adjusted P&L (USDT) | Stress P&L |
|---|---:|---:|
| Arithmetic | +7.883051 | +6.519480 |
| Geometric | +4.282894 | +3.962953 |
| B-ATR | −0.252902 | +0.027804 |
| D-ATR | +0.798124 | +0.418545 |

Funding made base B-ATR negative and reversed the B/D ranking. Geometric adjusted cycle P&L remained +4.448875/+4.150926; arithmetic became −0.022660/−1.306897. Overlay results are not feedback-aware replays.

R07's second-window geometric adjusted P&L was −8.849017 base / −9.031718 stress despite positive adjusted cycles +0.432305/+0.330986. Both windows lagged causal one-hour-lag inventory controls; second-window base/stress differences were −0.759192/−1.236461. D-ATR second-window base lost −0.324394; stress did not fill. Account profitability did not replicate.

The weekend study had 4,320h /180 days /26 complete UTC weekends, not 1,248 independent experiments. Geometric had no weekend fills or completed cycles in any of the 26. Saturday/Sunday/weekday hourly volatility was .1703%/.2042%/.4769%. Mean adjusted weekend contribution +.044849 USDT had IID 95% interval [−.285199,+.289076], two-week-block [−.309881,+.315559]. Removing the best weekend made aggregate −.102914; worst observed price return −4.5011%, trough −4.7452%. No weekend advantage was established.

R08's geometric adjacent gap was about 519.90 bp. Filled-order proportions 13.71%/10.17% and cancellations 80.65%/84.75% were model results, not exchange fill probabilities. Removing all transaction costs still left second-window adjusted P&L about −8.590506. Pause does not liquidate; rebuilding does not dispose of prior inventory. See [inventory-risk research](p7-r09-inventory-risk.md).

## Later official Demo: actual fills, not normal grid cycles

P8-R08 observed 8.28 days whole-account and 7.31 continuous Grid-family days. Whole-account net +.00551376 USDT, Grid net +.03436616: trading gross +.13200000, fees zero, funding −.09763384, unrealized zero. There were zero normal completed grid cycles: the actual .04@129.59 buy was closed by a breakout exit .04@132.89. A seven-USDT sleeve return was +.4909%, versus +.000687% against the idle 5,000-USDT account; peak actual held notional 5.1836 USDT.

The exit filled 155ms after submission, but breakout-to-exit lag was 7.7086h and incurred eight funding payments, consuming 73.97% of gross trading profit. The observed 22.9669 bp/h is a Demo stress regime. In the same mainnet window there were three eight-hour settlements, all zero. Early P7 zero-fill shadow observations remain historical facts, not a current claim that no exchange Grid fill has ever occurred.

## R10 versus R11: lifecycle changes mechanism attribution

R10 used 4,632 hourly bars over 193 days and 593 funding events; 27 nonoverlapping seven-day windows included 18 historical test windows. With actual mainnet funding, A/B-WF/C-WF mean returns were −.6937%/−.2100%/−.2752%. B−A +.4837 pp had bootstrap 95% interval [−.9850,+2.0813], Wilcoxon p=.5625; C−A +.4185 pp [−.4175,+1.5335], p=.4609. These did not establish positive alpha. Frozen strategy definitions: `configs/research/p8_r10_strategy_a_fixed.json`, `p8_r10_strategy_b_funding_sensitive.json`, `p8_r10_strategy_c_vol_adaptive.json`; 10-USDT full-collateral historical sleeve, .04 quantity, 3/2 bp fee/slippage.

R11's `UNIFIED_F11_F08_LIFECYCLE_V1` reuses those consumed windows; L0 is the old stranded-inventory baseline, L1 adds F11 authoritative limit exit, L2 adds F08 rotation. Its conclusions supersede R10's incomplete-lifecycle mechanism attribution, not its original observations:

- Under SWITCH_48H, ideal F11 alone changed A from −8.2101% to −.0275%, CVaR95 32.57%→.09%. Much of the old B exit advantage substituted for missing F11.
- Under full L2 delayed exit, SWITCH_48H A/B-WF returned −7.7329%/−.4175% (CVaR95 20.75%/2.10%); Demo-high-funding −7.6670%/zero. Causal entry/rotation gating retains conditional defensive value when repeated entries and exit friction matter.
- B2 entry-only and B5 entry-plus-funding-exit were exactly equal in **36 executed historical L1/L2 cells**, not all 50 possible combinations. The one-layer grid plus 2 bp slippage triggered breakout on the fill bar, absorbing B5 exit into F11. A zero-slippage interior-holding counterexample preserves the possibility of independent B5 exits elsewhere.
- Mainnet L2 ideal A/B/C means were −.4724%/−.3786%/−.3133%; delayed −3.0239%/−1.9034%/−1.8350%. Delayed C−A +1.19 pp had Holm p=.0437, but C still lost money. All were below cash. F08 increased A ideal fees .0297→.5102 USDT and slippage .0198→.3401 through repeated turnover.
- If inventory predates a funding switch and exit never fills, gating cannot release it: SWITCH_48H L2 unfilled B2/B5 lost −21.02%, versus A −23.37%. Zero fills under continuous high-funding gating are defensive inactivity, not alpha.

The outcome is `RESEARCH_INCONCLUSIVE`; `OOS_ADVANTAGE_SUPPORTED` was not met. Five execution assumptions and six random models produce conditional estimates, not L2 exchange guarantees. Fixed-parameter mechanism ablations are separate from lifecycle-reoptimized pipeline comparisons. Eight 1,024-path expansion cells lacked matching L0 paths (L0 had 512); their paired deltas are null / `COMPARISON_UNAVAILABLE`, not zero. Event-level single-exit verification covers 3,773 runs (338 deterministic +1,707 historical +1,728 representative MC); older bar-tail telemetry is not all-event certification.

Reproduce using archived R08/R09/R10/R11 frozen configuration and manifests, the original R04B snapshot and R10 data cache. R11's targeted correction entry point is `tools/research/recompute_p8_r11_review_fixes.py --r04b-snapshot <restored-certified-run> --cache-dir <original-cache> --output-dir <new-results> --workers <budget>`. Preserve generation, execution, funding-regime and fixed-versus-reoptimized identities when comparing results.

## Provenance and recovery

Source snapshot `433cd82`. Original research paths under `docs/research/`: `p7-r03-grid-lifecycle.md`, `p7-r04a-independent-sample.md`, `p7-r04b-historical-data.md`, `p7-r04b-e01-grid-study.md`, `p7-r05-funding-economics.md`, `p7-r07-temporal-stability.md`, `p7-r07-weekend-grid.md`, `p7-r08-grid-execution-economics.md`. Original financial reports: `docs/validation/p8-r08/REPORT.md`, `docs/validation/p8-r09/REPORT.md`, `docs/validation/p8-r10/REPORT.md`, `docs/validation/p8-r11/REPORT.md`; original P7 study directories retain frozen input/configuration identities. Use [history recovery](../validation/history/README.md) and [INDEX.csv](../validation/history/P13-04-INDEX.csv) filtered by original path for reports and receipts, or `git show 433cd82:<original-path>`. Never overwrite original evidence to extend a study; create a new immutable definition/run and write new payloads under `results/`.
