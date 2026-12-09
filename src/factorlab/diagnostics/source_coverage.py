import pandas as pd

def coverage_table(bars, calendar, symbols, start, end):
    """Monthly numerator/denominator on the actual observed benchmark calendar."""
    dates = pd.DatetimeIndex(calendar)
    dates = dates[(dates >= pd.Timestamp(start)) & (dates <= pd.Timestamp(end))]
    if dates.empty or dates.has_duplicates:
        raise ValueError("unique nonempty actual calendar required")
    rows = []
    for symbol in symbols:
        stock = bars.loc[bars.symbol.eq(symbol)].set_index("date").reindex(dates)
        observed = stock[[prefix + name for prefix in ("raw_", "adj_")
                          for name in ("open", "high", "low", "close")]].notna().all(axis=1)
        for month in dates.to_period("M").unique():
            chosen = dates.to_period("M") == month
            expected, count = int(chosen.sum()), int(observed.to_numpy()[chosen].sum())
            rows.append({"symbol": symbol, "month": str(month), "expected_actual_sessions": expected,
                         "paired_observed_sessions": count, "missing_sessions": expected - count,
                         "coverage_ratio": count / expected, "missing_cause": "UNKNOWN_UNVERIFIED"})
    return pd.DataFrame(rows)


def verified_benchmark_provenance(checked):
    """Publish the verifier's classification, never a legacy self-assertion."""
    manifest = checked["manifest"]
    if manifest["schema"] == "FIVE_YEAR_PILOT_MANIFEST_V3":
        return manifest["benchmark_provenance"]
    return {"status": checked["verification"]["calendar_origin"],
            "qualification": "Legacy cache dates are not independently bound to native index bytes"}
