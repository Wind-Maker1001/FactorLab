# Independent numerical and integration review

A separate read-only financial-method/code review examined schedule adjustment,
accrual/settlement treatment, yield derivatives, curve calibration and portfolio
aggregation, and evidence qualification.

Two reproduced defects were corrected:

- Modified-following at a covered month-end incorrectly required a business day
  in the next month. June 30, 2024 with complete June weekday coverage now adjusts
  to June 28; following still rejects absent July coverage. The regression also
  preserves the distinction between complete month coverage and a truncated month.
- Resource admission called full portfolio risk valuation before comparing its
  estimate to the budget. Structural validation is now separate from valuation;
  a regression replaces valuation with a failing function and verifies admission
  never calls it.

Boundary validation also identified an unidentifiable YTM case: Eurobond 30E/360
maps January 30 to January 31 to zero discount time. A one-day zero bond then has
a constant price for every yield, so returning a bracket endpoint would be wrong.
The solver now rejects zero positive-cashflow discount time, with a regression.

The review's numerical spot checks agreed with analytic duration/convexity and
parallel versus summed key-rate DV01 to central-difference accuracy. Additional
independent formula and QuantLib comparisons are recorded in the numerical JSON
receipts; these are controlled correctness checks, not market-data qualification.
