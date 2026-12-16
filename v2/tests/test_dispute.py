import os, sys, subprocess, json
from unittest import TestCase
from test_external_execution import session
from pathlib import Path
from tempfile import TemporaryDirectory
from decimal import Decimal as D
from test_synthetic_orders import Wire, SyntheticOrders
from fl2.portfolio import Portfolio


def replay(root, asset, mode, phase):
    root = Path(root)
    w = Wire(root, asset, "ok")
    ad = SyntheticOrders(asset, w, lambda: 60 * 10**9, shared_utc=True)
    stock = asset == "stock"
    price = 100 if stock else 100000
    unit = D("100.05" if stock else "33.39")
    oid = "X-60"
    rows = []
    queries = []
    orders = {}
    accepts = {}
    ids = {
        k: dict(w.scope, oid=k + "-60", symbol=k, remote="R" + k if stock else 17 + i)
        for i, k in enumerate("XY")
    }
    ack = lambda k: dict(ids[k], kind="accept", accepted_at=60)
    end = lambda k: dict(
        ids[k],
        kind="terminal",
        cumulative=0,
        ended_at=62,
        reason="canceled",
        authoritative=True,
        final_cumulative=True,
    )
    facts = [
        dict(
            ids["X"],
            kind="fill",
            qty=1,
            fid=fid,
            executed_at=61,
            price=str(px * (1 if stock else 1000)),
            fee=fee,
            settle_at=None,
            allocation_seq=i,
        )
        for i, (fid, px, fee) in enumerate([("9001", 99, "0.01"), ("7", 98, "0.03")], 1)
    ]

    def send(req):
        assert phase == "seed"
        k = req["symbol"]
        accepts[req["oid"]] = dict(symbol=k, remote=ids[k]["remote"])
        orders[req["oid"]] = dict(
            accepts[req["oid"]], filled=0, **{x: req[x] for x in ("qty", "limit", "tif", "reduce_only")}
        )
        return ack(k)

    w.send = send
    w.cancel = lambda _: sys.exit(99)
    w.reports = lambda after: [dict(x, delivery=i) for i, x in enumerate(rows[after:], after + 1)]

    def query(req):
        queries.append(req["oid"])
        assert not p.venue.db.in_transaction
        if phase == "seed":
            return None
        if mode == "generation" and phase == "replace":
            w.generation += 1
        return [dict(req, page=1, pages=1, complete=True, authoritative=True, fills=facts if req["oid"] == oid else [])]

    w.query_fills = query

    def account(token):
        image = dict(w.opening_snapshot(token), through=len(rows), acceptances=accepts, open_orders=orders)
        if phase == "seed":
            return image
        return dict(
            image,
            open_orders={},
            positions={"X": 2},
            cash="9802.96" if stock else "9999.96",
            executions={
                x["fid"]: {
                    k: x[k]
                    for k in (
                        "oid",
                        "remote",
                        "symbol",
                        "qty",
                        "price",
                        "fee",
                        "executed_at",
                        "settle_at",
                        "allocation_seq",
                    )
                }
                for x in facts
            },
        )

    w.account_snapshot = account
    with Portfolio(root, asset, adapter=ad) as p:
        a = p.account
        cut = lambda: ad.cut(p.venue)[1]
        count = lambda: p.venue.db.execute("SELECT count(*) FROM disputed").fetchone()[0]
        if phase == "seed":
            assert p.minute(
                60,
                {k: dict(price=price, volume=4, tradable=True) for k in "XY"},
                {"X": {"A": 1, "B": 1}, "Y": {"C": 1}},
            )
            (root / "orders.json").write_text(json.dumps([accepts, orders]))
            rows.extend(
                [dict(facts[1], allocation_seq=1), dict(facts[0], allocation_seq=2)]
                if mode == "correct"
                else facts
            )
            assert not p.reconcile(63) and cut() == 0 and count() == 2 and a.reserved == 3 * unit
            p.checkpoint()
            return
        accepts, orders = json.loads((root / "orders.json").read_text())
        rows.extend(
            {
                "zero": [end("X"), end("Y")],
                "other": [end("Y"), ack("Y")],
                "duplicate": [ack("X"), ack("X")],
                "short": [end("X")],
                "generation": facts,
                "correct": facts,
                "split": facts[:1],
            }[mode]
        )
        if mode in ("correct", "generation") and phase == "audit":
            rows.append(end("Y"))
        if phase == "audit" and mode in ("short", "split"):
            rows.append(end("Y") if mode == "short" else facts[1])
        if phase == "audit" and mode == "split":
            rows.append(end("Y"))
        ok = p.reconcile(64)
        admit = p.resume(65) if phase == "audit" else None
        assert {
            json.loads(raw)["fid"]
            for raw, in p.venue.db.execute("select body from disputed")
            if json.loads(raw)["kind"] == "fill"
        } == {"9001", "7"}
        if phase == "replace" and mode == "split":
            assert not ok and cut() == 1 and a.position("X") == 1 and a.reserved == 2 * unit
        elif mode == "correct" or (phase == "audit" and mode in ("generation", "split")):
            assert ok and a.position("X") == 2 and a.flows["A"] == D("-99.01") and (phase != "audit" or admit)
        else:
            assert (
                not ok
                and not admit
                and cut() == 0
                and a.reserved == 3 * unit
                and not a.position("X")
                and queries
            )
            if phase == "audit":
                rows[:] = [*facts, end("Y")]
                assert p.resume(66) and a.position("X") == 2 and not a.reserved
        p.checkpoint()


def crash(root, asset, phase):
    h, t, w = session(Path(root), asset)
    with h:
        p = h.portfolio
        a = p.account
        if phase == "exchange":
            assert h.tick(60, t)
            p.checkpoint()
        w.send = w.cancel = lambda *_: sys.exit(98)
        first, second = w.history
        w.add(*([first] * 256), second, w.end, first, second)

        def query(req):
            assert not p.db.in_transaction and not p.venue.db.in_transaction
            if phase in ("missing", "gap"):
                return None
            return [
                dict(
                    req,
                    complete=True,
                    authoritative=True,
                    page=i,
                    pages=2,
                    fills=[dict(x, settle_at=None) for x in w.history[:i]],
                )
                for i in (1, 2)
            ]

        w.query_fills = query
        if phase == "exchange":
            w.query_fills = lambda req: None
            assert not p.reconcile(63) and not a.position("X")
            w.rows[0] = dict(w.rows[0], revision=2)
            assert not p.reconcile(63)
            assert not p.reconcile(63)
            w.query_fills = query
        if phase == "marked":
            resolve = p._adapter.resolve
            def mark(venue, evidence):
                resolve(venue, evidence)
                os._exit(74)
            p._adapter.resolve = mark
        if phase == "resolved":
            p._adapter.resolve = lambda *_: os._exit(73)
        if phase in ("marked", "done"):
            rows = p.venue.db.execute("SELECT delivery, body, done FROM disputed").fetchall()
            assert len(rows) == 261 and all(done == (phase == "done") for _, _, done in rows)
            assert {json.loads(body).get("revision") for key, body, _ in rows if key == 1} == {None, 2}
        original = p.append_many

        def append(page):
            if phase == "exchange":
                os._exit(71)
            original(page)
            if phase == "page":
                os._exit(72)

        p.append_many = append
        before = p.dump()
        ok = p.reconcile(64)
        if phase in ("missing", "gap"):
            assert not ok and before == p.dump() and a.position("X") == (phase == "gap") and a.reserved
        else:
            assert ok and a.position("X") == 2 and not a.reserved and a.fees == D(".10")


class Dispute(TestCase):
    def test_ordinary_reverse_withdrawn(self):
        for asset in ('stock', 'perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                root = Path(tmp)
                h, ticks, w = session(root, asset)
                with h:
                    p = h.portfolio
                    assert h.tick(60, ticks)
                    w.add(w.end)
                    assert p.reconcile(63)
                    w.add(*reversed(w.history))
                    with self.assertRaisesRegex(ValueError, 'allocation order'):
                        p.reconcile(64)
                    assert p.account.remote_cursor == p.venue.report_tail == 4
                    assert p._adapter.cut(p.venue)[1] == 1
                    p.checkpoint()
                h, _, w = session(root, asset)
                with h:
                    p = h.portfolio
                    w.send = w.cancel = self.fail
                    w.add(w.end)
                    assert not p.reconcile(65)
                    assert not p.account.position('X') and p.account.reserved
                    raw = p.venue.db.execute('SELECT body FROM disputed WHERE done=0 ORDER BY delivery')
                    assert [json.loads(x) for x, in raw] == [dict(row, delivery=i) for i, row in enumerate(reversed(w.history), 2)]
                    first, second = w.history
                    w.add(first, second, *([first] * 255), second)
                    assert p.reconcile(66)
                    assert p.account.position('X') == 2 and p.account.fees == D('.10')
                    assert not p.account.reserved and not p.account.pending
                    assert not p.venue.db.execute('SELECT 1 FROM disputed WHERE done=0').fetchone()
                    p.checkpoint()
                h, _, w = session(root, asset)
                with h:
                    p = h.portfolio
                    w.send = w.cancel = self.fail
                    w.add(w.end, first, second, *([first] * 255), second, first, second)
                    assert p.reconcile(67)
                    assert p._adapter.cut(p.venue)[1] == len(w.rows)
                    assert p.account.remote_cursor == p.venue.report_tail == 3 + len(w.rows)
                    assert p.account.position('X') == 2 and p.account.fees == D('.10')

    def test_replacement(self):
        for asset in ("stock", "perp"):
            for mode in ("zero", "other", "duplicate", "short", "split", "correct", "generation"):
                with self.subTest(asset=asset, mode=mode), TemporaryDirectory() as root:
                    for phase in ("seed", "replace", "audit"):
                        replay(root, asset, mode, phase)

    def test_interrupted_resolution(self):
        for asset in ("stock", "perp"):
            with self.subTest(asset=asset), TemporaryDirectory() as root:
                for phase, code in [
                    ("exchange", 71),
                    ("missing", 0),
                    ("page", 72),
                    ("gap", 0),
                    ("resolved", 73),
                    ("marked", 74),
                    ("done", 0),
                ]:
                    self.assertEqual(
                        subprocess.run([sys.executable, "-B", __file__, root, asset, phase]).returncode, code
                    )


if __name__ == "__main__":
    crash(*sys.argv[1:])
