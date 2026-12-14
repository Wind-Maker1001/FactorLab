# Record-close simulation

`Portfolio.minute(..., actions=[...])` uses explicit simulated USD cash equities, not actual exchange conventions. Use the same clock as `minute` (UTC seconds); convert every date to UTC milliseconds for `fl2.history.holding_returns`. Submit revisions when visible. A future revision supplied early is ignored, not queued. A visible announcement remains scheduled until its effective tick. Supply the raw post-action mark at conversion; targets and all prices on that tick are post-conversion. All actions precede that tick's matching; record close includes fills through the end of the record tick including arrival matches. The record tick must have a mark for the instrument.

```python
terms = dict(id='D1', asset='ABC', source='fixture', currency='USD', rule='sim_record_close',
             basis='pre_split_share', type='cash', amount='1', record=120, effective=180,
             planned=300, announced_at=30, disclosed_at=60, available_at=60, revision=1, cancelled=False)
payment = dict(terms, revision=2, paid='1', paid_at=360, available_at=360)
```

IDs are unique within the account. Revisions are complete terms, with the same asset, source, currency, type, record and effective time. Available time is the latest of announcement, disclosure and actual knowledge. At effective time, per-owner claims enter NAV but not spendable cash. `paid` is cumulative actual USD per record share, not an instruction to pay the plan. Omission leaves posted cash unchanged; after payment a downward correction can create a negative claim until evidence of reversal arrives. Include cumulative settlement in subsequent snapshots. Rounding is to cents per instance. `cancelled=True` reduces entitlement to zero. Anonymous legacy dividend events and identified cash actions cannot mix for one instrument. Use the same source revision only for identical evidence.

For `type='split'`, replace amount/record/planned with positive integers `new` and `old`. Same-day dividends use record shares. Convert outstanding holdings, not entry notional. Reject fractional owner lots, outstanding orders, simultaneous conversions in the same symbol and late conversion across subsequent fills. Existing fills are never rewritten. This path does not model taxation, fractional settlement or exchange order repricing.

`holding_returns(snapshot, asset=..., version=..., grid=..., cutoff=...)` takes an ascending open-close grid, `session` and raw `close` facts plus `snapshot['actions']`. Declare `currency`, `actions_complete_through` and `actions_available_at` in `meta` for the versioned action coverage. Unknown coverage is not a zero dividend. Initial ownership begins at the first close. For each pair of successive closes the result reports decimal simple returns on raw price, split-adjusted holdings, and gross holdings plus cumulative non-reinvested cash and receivables. A missing close invalidates adjacent intervals; no bridging. Vendor adjusted prices are not inputs. This is an as-of calculation, not a forecast: respect each row's `available_at`. No tax or trading fees enter the research return. For account comparisons separate trade fees from the invested amount.
