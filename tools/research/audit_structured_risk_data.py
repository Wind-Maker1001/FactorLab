"""Bounded read-only audit of existing BigQuant archives; no extraction or repair."""
from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
import zipfile

import numpy as np
import pandas as pd


def table_window(archive, table, start, end, *, columns=None):
    prefix = f"{archive.stem}/{table}/"
    with zipfile.ZipFile(archive) as z:
        schema = json.loads(z.read(prefix+"schema.json"))
        members = []
        for name in z.namelist():
            if not name.startswith(prefix) or not name.endswith(".parquet"):
                continue
            first, last = Path(name).stem.split("_")
            if first <= end and last >= start:
                members.append(name)
        frames = [pd.read_parquet(io.BytesIO(z.read(name)), columns=columns) for name in members]
    frame = pd.concat(frames, ignore_index=True)
    frame = frame.loc[frame.date.between(start, end)].copy()
    return frame, {"table": table, "members_read": members, "schema": schema,
                   "window_rows": len(frame), "window_dates": int(frame.date.nunique())}


def audit(root, start, end):
    output = {"requested_window": [start, end], "source": "existing BigQuant export; not official historical availability certification"}
    membership, m = table_window(root/"index.zip", "cn_stock_index_component", start, end)
    weights, w = table_window(root/"index.zip", "cn_stock_index_weight", start, end)
    target_codes = {"000905.SH", "000905", "399905.SZ", "399905"}
    for frame, result in ((membership, m), (weights, w)):
        selected = frame.loc[frame.instrument.isin(target_codes)]
        result.update(target_rows=len(selected), target_dates=int(selected.date.nunique()),
            target_assets=int(selected.member_code.nunique()),
            target_duplicate_keys=int(selected.duplicated(["date", "instrument", "member_code"]).sum()),
            observed_index_examples=sorted(frame.instrument.unique().tolist())[:10])
        if "weight" in selected:
            totals = selected.groupby(["date", "instrument"]).weight.sum(min_count=1)
            result.update(missing_weights=int(selected.weight.isna().sum()),
                negative_weights=int((selected.weight < 0).sum()),
                observed_weight_sum_min=None if totals.empty else float(totals.min()),
                observed_weight_sum_max=None if totals.empty else float(totals.max()),
                unit_status="UNKNOWN: no unit declared by schema; sums are descriptive, no rescaling",
                official_history_status="UNVERIFIED: export schema has no known_at/publication/revision contract")
    output["membership"], output["weights"] = m, w
    industry, ind = table_window(root/"industry.zip", "cn_stock_industry_component", start, end)
    ind.update(classification_systems=sorted(industry.industry.dropna().unique().tolist()),
        pit_status="UNVERIFIED: effective observation date is not a historical known_at")
    output["industry"] = ind
    prices, price = table_window(root/"stock.zip", "cn_stock_real_bar1d", start, end,
        columns=["date", "instrument", "open", "close", "pre_close", "volume"])
    selected_members = membership.loc[membership.instrument.isin(target_codes), ["date", "member_code"]].drop_duplicates()
    joined = selected_members.merge(prices, left_on=["date", "member_code"], right_on=["date", "instrument"],
                                    how="left", validate="one_to_one", indicator=True)
    price.update(member_days=len(joined), unmatched_member_days=int(joined._merge.ne("both").sum()),
        missing_open_close=int(joined[["open", "close"]].isna().any(axis=1).sum()),
        nonfinite_observed_prices=int(np.isinf(joined[["open", "close"]].to_numpy(dtype=float)).sum()),
        return_contract="raw price changes do not establish corporate-action-complete total returns")
    output["prices"] = price
    output["qualification"] = {
        "enhanced_index_financial_study": "DATA_LIMITED",
        "risk_exposures": "statistical risk can be estimated; historical economic style exposure provenance unqualified",
        "actual_old_holdings": "not supplied as a historical account snapshot; generated targets are not actual holdings",
        "restrictions_costs": "execution machinery exists; complete historical rules, status and observed account costs not established",
        "reason": "dated vendor observations alone do not establish official historical weights, PIT industries, or executable total-return accounts",
    }
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--start", default="2025-01-01")
    parser.add_argument("--end", default="2025-01-31")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.root, args.start, args.end)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
    print(json.dumps(result["qualification"], ensure_ascii=False))


if __name__ == "__main__":
    main()
