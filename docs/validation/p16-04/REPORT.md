# P16-04 Funding Carry official Demo deployment

## Delivery state

Investigation started on 2026-12-02 from main `71dc77ae6f6dd502a1aeaab0470220aef9ec6d74`, branch `feat/p16-04-funding-carry`. Engineering, deployment, official execution and merge readiness are not yet accepted. Financial evidence remains `FINANCIAL_EVIDENCE_INSUFFICIENT`.

The state-only Funding Carry warmup change `467c86af` is already included in main. Prerequisite generic MARKET trades and 30-symbol acquisition measurements are not Funding Carry deployment or trading evidence.

## Original Owner baseline

Read-only systemd inspection at approximately 2026-12-02 09:53 UTC found Binance `factorlab-demo-execute.service` failed, while Alpaca Paper and TradFi Observer remained active. The original Binance process exited at 08:01:43 UTC with status 78 and `POLL_OR_CONSUMER_FAILED` / `SAFETY_BLOCKED`. Its last recovery reason was `R13_QUOTE_GAP`; this is the observed error classification, not a proven root cause.

The actual running configuration points to source `/opt/factorlab/releases/p16-03-execution-quote-v1/src`, interpreter `/opt/factorlab/releases/p10-12-reset-margin/venv/bin/python`, and original state root `/var/lib/factorlab-demo/execute-state-reset-20261128`. The older `/var/lib/factorlab-demo/execute-state` directory is not the current ledger. Although service splitting has merged, this host inspection found the original combined Execute service, not a deployed split topology.

The retained health snapshot ended at 08:01:43 UTC; its account projections are historical, not current official balances. It records three running instance entries, 30 USDT allocated in total, cumulative POST consumption 15 / 100,000 and submitted notional 90.9554100 / 500,000 USDT. Existing instances are `p10-12-binance-one-reset-20261128`, `p10-12-binance-two-reset-20261128`, and `p16-02-short-validation`. No Funding Carry instance appears in that snapshot. Current registry and allocation records still require inspection.

Direct read-only registry and capital-table inspection confirms exactly those three non-legacy instance bindings and allocations, each 10 USDT, with `capital_accounts.budget=30` and mode `SHARED_SAME_DIRECTION`. There is no Funding Carry binding, allocation or capital event. Original claims retain DOGE quantity 104 and zero XRP/NVDA quantities. This is persisted ownership evidence, not a fresh exchange reconciliation.

No authorization to allocate research capital of 10,000 USDT follows from these records. Cumulative turnover authorization and unallocated exchange cash are not independent strategy capital authorization.

Following the baseline and preliminary sizing analysis, an additional independent 1,000 USDT Funding Carry allocation was authorized on 2026-12-02 from the same Demo account's unallocated funds. The original three 10-USDT allocations, account loss ceiling and cumulative execution ceilings must remain unchanged. The intended aggregate allocated budget is therefore 1,030 USDT, subject to fresh account reconciliation and existing CapitalPolicy admission. This authorization is not yet evidence that the allocation has been applied.

The failed process consumed 1h 4min 12.383s CPU, with systemd peak memory 165.6 MB and peak swap 55.9 MB. These measurements describe the pre-existing process segment, not Funding Carry incremental consumption. Its health snapshot reports approximately 2.37 GB disk free; deployment sizing must account for existing storage usage without deleting ledgers.

## Current official research-universe qualification

Credential-free official Demo GET evidence is retained in `official-market.json` (exchangeInfo, book tickers, server time and premiumIndex). Of the fixed 30 research symbols, 26 contracts report `TRADING`, `PERPETUAL` and MARKET support. `ICPUSDT` is absent; `FTMUSDT`, `EOSUSDT` and `WAVESUSDT` report `SETTLING` and are not opening-executable. None is replaced. Contract qualification alone does not prove liquidity, funding coverage or a legal natural basket.

Preliminary minimum capital at observed mark prices, applying MARKET minimum quantity, quantity step and minimum notional to a 0.08 target weight: BTC requires 0.0009 BTC, 53.7138 USDT leg notional, or 671.4225 USDT strategy capital; ETH requires approximately 250.1908 USDT strategy capital. These are price/filter sizing floors, not full execution admission: actual bid/ask, common-executor rounding, margin, fees and concurrent ownership remain relevant. No natural ten-leg basket has yet been computed. At the baseline, authorized unallocated strategy capital was zero; the subsequently authorized independent 1,000-USDT allocation is recorded above and remains subject to public capital admission.

## Frozen contract sources

- `results/p14-04-alpha-discovery/accounts/base/frozen-contract.json`
- `configs/research/p14_04_alpha_discovery.json`
- `configs/research/p15_r01_funding_carry.json`
- `results/p15-r01-funding-carry/prospective-contract.json`

Verified portable provenance is retained in `research-evidence.json`; exact full-pool official contract qualification is retained in `execution-qualification.json` (26 conditional execution candidates, four unavailable). The original configuration byte receipt is the LF Git blob, whereas the completed audit and account-summary receipts match their retained CRLF files. Both original byte identities and canonical configuration identity were validated through `research_evidence()` without rewriting frozen receipts.

The installed Execute interpreter initially lacked NumPy, Pandas and the Funding Carry/shared research modules. Exact package dependencies NumPy 2.3.4 and Pandas 2.3.3 were installed successfully into the existing interpreter environment, adding python-dateutil 4.0.0 and pytz 2026.6; existing tzdata 2026.6 was retained. Additive strategy-source staging and isolated loading are pending. Existing Owner execution modules are not included in the additive source payload.

## Consumer corrections and regression

Two concrete consumer admission defects were identified. First, the strategy declared research capital 10,000 USDT as its execution request; both the builder and isolated runtime lacked an independent execution-budget argument. The optional `execution_budget_usdt` / `--execution-budget-usdt` now changes only the requested execution allocation. The frozen configuration, identity and mathematical inputs remain unchanged; the omitted-argument behavior remains compatible.

Second, the existing `executable_symbols` qualification mask affected target selection but not `spec.symbols`. Official admission therefore attempted to obtain trading context and capital ownership for absent/settling contracts. The execution declaration now uses the qualified subset, while observation state and research score construction continue to iterate the complete frozen 30-symbol configuration. Missing observations remain missing, do not become synthetic bars/funding, and are excluded by the original research eligibility calculation. Explicit zero targets cover the admitted execution universe, not contracts that cannot be traded.

Budget, qualified-universe and shared historical-warmup regression: 33 passed in 44.97 seconds, including isolated package loading and identical full-window decisions/state under default versus 1,000-USDT execution budgets. The builder also exposes existing Demo-only validation admission without claiming champion promotion or financial qualification; focused admission regression passed (11 tests in 30.36 seconds), including real package installation and isolated Demo-only loading, plus rejection of a default package by the Demo-validation candidate path.

TODO: Record verified artifact identities, final execution sizing, actual package/instance identity, durable warmup and natural decision receipts, financial reconciliation, incremental resources, final focused regressions, trusted CI and PR/HEAD as each becomes available. Do not label generic prerequisite evidence as this strategy's official results.
