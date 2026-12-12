import argparse
import json
import sqlite3
from pathlib import Path

from decimal import Decimal as D, ROUND_HALF_UP

from fl2.simulation import compare, stream


def verify(rows, folder, asset, model):
    cash = D(10000)
    cost = fees = D(0)
    qty = 0
    ids = set()
    for row, (tick, _) in zip(rows, stream(folder, asset, model), strict=True):
        price = D(str(tick["price"]))
        if asset == "perp":
            cash -= (qty * price * D(str(tick.get("funding", 0)))).quantize(D(".01"), rounding=ROUND_HALF_UP)
        for f in row["fills"]:
            assert f["fid"] not in ids
            ids.add(f["fid"])
            change, paid, fee = f["qty"], D(f["price"]), D(f["fee"])
            if asset == "stock":
                cash -= change * paid
            elif change > 0:
                cost += change * paid
            else:
                released = (-cost * change / qty).quantize(D(".01"), rounding=ROUND_HALF_UP)
                cost -= released
                cash -= change * paid + released
            fees += fee
            cash -= fee
            qty += change
        assert qty == int(row["position"]) == sum(row["positions"].values())
        assert cash == D(row["cash"]) and fees == D(row["fees"])
        assert cash + qty * price - cost == D(row["nav"])


def audit(root, output):
    raw = json.loads((root / "forecasts.json").read_text())
    results = {}
    for asset in ("stock", "perp"):
        forecasts = {f["observed_at"]: f for f in raw if f["asset"] == asset and f["model"] == "garch11"}
        orders = {}
        hits = []
        for suffix, table in (("", "events"), ("-venue", "facts")):
            path = root / f"{asset}{suffix}.sqlite"
            db = sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1", uri=True)
            fills = []
            for body, in db.execute(f"select body from {table} order by seq"):
                row = json.loads(body)
                if row["kind"] == "mark":
                    now = row["time"]
                if row["kind"] == "decision" and (order := row["order"]):
                    forecast = forecasts[row["state"]["asof"]]
                    orders[order["oid"]] = dict(created=now, send_before=order["expires_at"],
                                               forecast_end=forecast["expires_at"], published=forecast["published_at"])
                if row["kind"] == "fill":
                    row.pop("seq", None)
                    fills.append(row)
            db.close()
            if not suffix:
                local = fills
        trace = json.loads((root / f"{asset}-execution.json").read_text())
        assert local == fills == [f for row in trace for f in row["fills"]]
        for row in trace:
            for f in row["fills"]:
                hits.append(dict(**orders[f["oid"]], **f, time=row["time"]))
        late = [r for r in hits if r["time"] > r["send_before"]]
        results[asset] = dict(total=len(hits), late=len(late), distinct=len({r["oid"] for r in late}),
                              equal=sum(r["time"] == r["send_before"] for r in hits),
                              forecast_expired=sum(r["time"] >= r["forecast_end"] for r in hits))
        (output / f"{asset}-audit.json").write_text(json.dumps(hits))
    for name in ("minutes.json", "forecasts.json"):
        (output / name).write_bytes((root / name).read_bytes())
    for key in compare(output):
        pair = []
        for folder in root, output:
            rows = json.loads((folder / (key+".json")).read_text())
            verify(rows, folder, key.split('-')[0], 'ewma' if key.endswith('ewma') else 'garch11')
            final = rows[-1]
            pair.append(dict(orders=final["orders"], fills=sum(len(r["fills"]) for r in rows),
                             position=final["position"], fees=final["fees"], nav=final["nav"],
                             net_return=float(final["nav"])/10000-1))
        results[key] = dict(before=pair[0], after=pair[1])
    (output / "timing.json").write_text(json.dumps(results, indent=2))
    print(results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    audit(args.root.resolve(), args.output)
