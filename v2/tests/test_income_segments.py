import sys, os, json, sqlite3, subprocess, unittest
from pathlib import Path
from contextlib import ExitStack, closing
from types import SimpleNamespace
from tempfile import TemporaryDirectory

tests = Path(__file__).resolve().parent
sys.path[:0] = [str(tests), str(tests.parent / "tools")]
from funding_snapshot import _reader
from test_synthetic_orders import setup
from fl2.portfolio import Portfolio
from income_segments import Segments

T = 1700000000000


class Pages:
    def __init__(self, mode):
        self.mode = mode
        self.calls = 0

    def __call__(self, labels, params):
        self.calls += 1
        lo, hi = params["startTime"], params["endTime"]
        rows = [
            dict(
                labels,
                asset="USDT",
                incomeType="FUNDING_FEE",
                time=T + t,
                tranId=i,
                income=v,
            )
            for t, i, v in [
                (1, 1, "-.1"),
                (5, 2, ".2"),
                (5, 3, "-.2"),
                (9, 4, ".1"),
                (11, 5, "-.3"),
                (11, 6, ".3"),
                (18, 7, "-.1"),
                (21, 8, ".1"),
                (28, 9, ".2"),
            ]
            if lo <= T + t <= hi
        ]
        if self.mode == "foreign":
            rows[0]["account"] = "wrong"
        if self.mode == "omit":
            rows = [r for r in rows if r["tranId"] not in (5, 6)]
        if self.mode == "withdraw":
            rows = [r for r in rows if r["tranId"] != 1]
        if self.calls > 1:
            if self.mode == "offline":
                raise ConnectionError()
            if self.mode == "partial":
                return None
        size = params["limit"]
        offset = (params.get("page", 1) - 1) * size
        return rows[offset : offset + size]


def exercise(root, phase):
    _, _, w, ad, _ = setup(root, "perp", "ok")
    with Portfolio(root, "perp", adapter=ad) as p:
        db = p.db
        if phase == "nested":
            db.execute("CREATE TABLE caller(n INTEGER)")
            db.execute("INSERT INTO caller VALUES(1)")
            Segments(p)
            assert db.in_transaction
            db.rollback()
            assert not db.execute(
                "SELECT 1 FROM sqlite_master WHERE name IN ('income_segments','income_originals','income_time')"
            ).fetchall()
        s = Segments(p)

        def state():
            return [(a - T, b - T) for a, b in s.ranges("X")], [
                json.loads(r)["tranId"]
                for r, in db.execute("select raw from income_originals order by ms,id")
            ]

        def check(bounds, ids):
            assert (
                state() == (bounds, ids)
                and not p.account.funding
                and not p.account.remote_cursor
            )

        def take(a, b, floor=0, mode="ok"):
            before = state()
            scope = dict(w.scope, symbol="X", from_ms=T + floor, through_ms=T + 29)
            if mode == "wrong":
                scope["account"] = "other"
            try:
                s.capture(
                    "X",
                    T + a,
                    T + b,
                    lambda: None if mode == "unknown" else scope,
                    Pages(mode),
                    limit=2,
                )
            except (ValueError, ConnectionError) as e:
                assert (
                    mode
                    in (
                        "unknown",
                        "offline",
                        "partial",
                        "wrong",
                        "foreign",
                        "withdraw",
                        "expired",
                    )
                    and state() == before
                )
            else:
                assert mode in ("ok", "omit")

        prefix = [1, 2, 3, 4]
        split = prefix + [7, 8, 9]
        if phase == "nested":
            with ExitStack() as stack:

                def view():
                    reader = _reader(stack, db)
                    return tuple(
                        reader.execute("SELECT count(*) FROM " + table).fetchone()[0]
                        for table in ("caller", "income_originals", "income_segments")
                    )

                db.execute("INSERT INTO caller VALUES(2)")
                take(0, 9)
                assert db.in_transaction and view() == (0, 0, 0)
                check([(0, 9)], [1, 2, 3, 4])
                db.rollback()
                check([], [])
                take(0, 9)
                assert view() == (0, 4, 1)
                old = _reader(stack, db)
                assert (
                    old.execute("select count(*) from income_originals").fetchone()[0]
                    == 4
                )
                db.execute("INSERT INTO caller VALUES(3)")
                db.execute(
                    "CREATE TEMP TRIGGER fail BEFORE INSERT ON income_segments BEGIN SELECT RAISE(ABORT,'injected'); END"
                )
                try:
                    take(10, 14)
                except sqlite3.IntegrityError as exc:
                    assert str(exc) == "injected"
                else:
                    raise AssertionError("expected injected failure")
                assert db.in_transaction and view() == (0, 4, 1)
                check([(0, 9)], [1, 2, 3, 4])
                db.commit()
                assert view() == (1, 4, 1)
                db.execute("DROP TRIGGER fail")
                take(10, 14)
                p.checkpoint()
                assert (
                    old.execute("select count(*) from income_originals").fetchone()[0]
                    == 4
                )
                assert view() == (1, 6, 1)
                w.query_funding = None
                assert not p.resume(60)
        elif phase == "post":
            check([(0, 14)], list(range(1, 7)))
            assert db.execute("select n from caller").fetchall() == [(3,)]
        elif phase == "durable":
            take(10, 14, mode="omit")
            check([(10, 14)], [])
            take(10, 14)
            s.capture(
                "Y",
                T + 10,
                T + 14,
                lambda: dict(w.scope, symbol="Y", from_ms=T, through_ms=T + 29),
                Pages("ok"),
            )
            os._exit(72)
        elif phase == "reopened":
            assert s.ranges("X") == s.ranges("Y") == [(T + 10, T + 14)]
            assert db.execute(
                "SELECT symbol,count(*) FROM income_originals GROUP BY symbol ORDER BY symbol"
            ).fetchall() == [("X", 2), ("Y", 2)]
            assert not p.account.funding and not p.account.remote_cursor
        elif phase == "seed":
            take(0, 9)
            check([(0, 9)], prefix)
            take(7, 29, mode="offline")
        elif phase == "suffix":
            check([(0, 9)], prefix)
            for mode in ("unknown", "partial", "wrong", "foreign"):
                take(7, 29, 15, mode)
            take(7, 14, 15, "expired")
            take(7, 29, 15)
            check([(0, 9), (15, 29)], split)
        elif phase == "crash":
            db.create_function("die", 0, lambda: os._exit(71))
            db.execute(
                "CREATE TEMP TRIGGER fault BEFORE INSERT ON income_segments BEGIN SELECT die(); END"
            )
            take(10, 14)
        elif phase == "repair":
            check([(0, 9), (15, 29)], split)
            take(10, 14)
            take(0, 29)
            take(0, 29, mode="withdraw")
            check([(0, 29)], list(range(1, 10)))
            p.checkpoint()
        elif phase == "audit":
            check([(0, 29)], list(range(1, 10)))
        elif phase == "short":
            take(0, 17, 15)
            check([(15, 17)], [])
            take(18, 29, 15)
            check([(15, 29)], [7, 8, 9])
        elif phase == "limit":
            take(0, 29, mode="omit")
            check([(0, 29)], split)
            w.query_funding = None
            assert not p.resume(60)
            take(11, 11)
            check([(0, 29)], list(range(1, 10)))
            with unittest.TestCase().assertRaisesRegex(ValueError, "missing pinned"):
                s.capture(
                    "X",
                    T + 11,
                    T + 11,
                    lambda: dict(w.scope, symbol="X", from_ms=T, through_ms=T + 29),
                    Pages("omit"),
                    limit=2,
                )
            check([(0, 29)], list(range(1, 10)))
            assert not p.resume(61)


class IncomeSegments(unittest.TestCase):
    def test_raw_pages(self):
        for mode in (
            "empty",
            "exact",
            "five",
            "silent",
            "absent",
            "stall",
            "conflict",
            "short_repeat",
            "full_repeat",
            "lost_boundary",
            "moving",
            "cap",
            "short_omission",
        ):
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                root = Path(tmp)
                _, _, w, ad, _ = setup(root, "perp", "ok")
                with Portfolio(root, "perp", adapter=ad) as p:
                    s = Segments(p)
                    scope = dict(w.scope, symbol="X", from_ms=T, through_ms=T + 9)
                    calls = []

                    def fetch(labels, params):
                        n = params.get("page", 1)
                        calls.append((params["startTime"] - T, n))
                        self.assertEqual(params["endTime"], T + 9)
                        if mode == "absent" or mode == "silent" and len(calls) > 1:
                            return None
                        if (
                            mode == "empty"
                            or mode == "lost_boundary"
                            and len(calls) > 1
                        ):
                            return []
                        if n == 2 and mode == "moving":
                            scope["from_ms"] = T + 6
                            return []
                        ids = list(range(1, 6))[2 * n - 2 : 2 * n]
                        if n == 2:
                            ids = {
                                "stall": [1, 2],
                                "exact": [],
                                "short_repeat": [2],
                                "full_repeat": [2, 3],
                                "short_omission": [3],
                            }.get(mode, ids)
                        return [
                            dict(
                                labels,
                                asset="USDT",
                                incomeType="FUNDING_FEE",
                                time=T + 5,
                                tranId=i,
                                income=(
                                    "-.9"
                                    if mode == "conflict" and len(calls) > 1
                                    else ".1"
                                ),
                            )
                            for i in ids
                        ]

                    def capture():
                        s.capture(
                            "X",
                            T,
                            T + 9,
                            lambda: scope,
                            fetch,
                            limit=2,
                            max_pages=3 if mode == "cap" else 4,
                        )

                    counts = {"empty": 0, "exact": 2, "five": 5, "short_omission": 3}
                    if mode in counts:
                        capture()
                        self.assertEqual(s.ranges("X"), [(T, T + 9)])
                        if mode == "five":
                            self.assertEqual(calls, [(0, 1), (5, 1), (5, 2), (5, 3)])
                    else:
                        with self.assertRaises(ValueError):
                            capture()
                        self.assertEqual(s.ranges("X"), [])
                    self.assertEqual(
                        p.db.execute(
                            "SELECT count(*) FROM income_originals"
                        ).fetchone()[0],
                        counts.get(mode, 0),
                    )

    def test_fixed_cut(self):
        for mode in ("expand", "floor", "ceiling", "account", "symbol"):
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                root = Path(tmp)
                _, _, w, ad, _ = setup(root, "perp", "ok")
                with Portfolio(root, "perp", adapter=ad) as p:
                    s = Segments(p)
                    scope = dict(w.scope, symbol="X", from_ms=T + 1, through_ms=T + 18)
                    pages = Pages("ok")

                    def fetch(labels, q):
                        self.assertEqual(q["endTime"], T + 18)
                        rows = pages(labels, q)
                        if mode == "expand":
                            scope["through_ms"] += 1
                            scope["from_ms"] = T
                        elif pages.calls == 2:
                            if mode == "floor":
                                scope["from_ms"] += 1
                            elif mode == "ceiling":
                                scope["through_ms"] -= 1
                            else:
                                scope[mode] = "other"
                        return rows

                    def take():
                        s.capture("X", T, T + 29, lambda: scope, fetch, limit=2)

                    if mode == "expand":
                        take()
                        self.assertGreater(pages.calls, 2)
                        self.assertEqual(s.ranges("X"), [(T + 1, T + 18)])
                        self.assertEqual(
                            p.db.execute(
                                "SELECT count(*) FROM income_originals"
                            ).fetchone()[0],
                            7,
                        )
                    else:
                        with self.assertRaises(ValueError):
                            take()
                        self.assertEqual(s.ranges("X"), [])

    def test_late_behind_cursor(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, _, w, ad, _ = setup(root, "perp", "ok")
            with Portfolio(root, "perp", adapter=ad) as p:
                s = Segments(p)

                def readable():
                    return dict(w.scope, symbol="X", from_ms=T, through_ms=T + 29)

                def fetch(labels, q):
                    rows = Pages("ok")(labels, dict(q, limit=100))
                    if q["startTime"] <= T + 11:
                        rows = [r for r in rows if r["tranId"] != 6]
                    return rows[: q["limit"]]

                s.capture("X", T + 10, T + 29, readable, fetch, limit=2)

                def ids():
                    return [
                        i
                        for i, in p.db.execute(
                            "SELECT id FROM income_originals ORDER BY id"
                        )
                    ]

                self.assertEqual(ids(), ["5", "7", "8", "9"])
                s.capture("X", T + 11, T + 18, readable, Pages("ok"), limit=2)
                self.assertEqual(ids(), ["5", "6", "7", "8", "9"])
                self.assertEqual(s.ranges("X"), [(T + 10, T + 29)])

    def test_interleaved_commits(self):
        for mode in ("rich_first", "lean_first", "stale"):
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                root = Path(tmp)
                _, _, w, ad, _ = setup(root, "perp", "ok")
                with Portfolio(root, "perp", adapter=ad) as p:
                    s = Segments(p)
                    path = p.db.execute("PRAGMA database_list").fetchone()[2]

                    def readable():
                        return dict(w.scope, symbol="X", from_ms=T, through_ms=T + 29)

                    def fetch(labels, q):
                        lean = mode == "lean_first"
                        rows = Pages("ok" if lean else "omit")(labels, q)
                        with closing(sqlite3.connect(path)) as db:
                            other = Segments(SimpleNamespace(db=db))
                            other.capture(
                                "X",
                                T + 11,
                                T + 18,
                                readable,
                                Pages("omit" if lean else "ok"),
                            )
                        return rows

                    def take():
                        s.capture("X", T + 10, T + 18, readable, fetch)

                    if mode == "stale":
                        p.db.execute("BEGIN")
                        self.assertEqual(s.ranges("X"), [])
                        with self.assertRaises(sqlite3.OperationalError) as exc:
                            take()
                        self.assertEqual(
                            exc.exception.sqlite_errorname, "SQLITE_BUSY_SNAPSHOT"
                        )
                        self.assertTrue(p.db.in_transaction)
                        p.db.rollback()
                    elif mode == "rich_first":
                        with self.assertRaisesRegex(ValueError, "missing pinned"):
                            take()
                    else:
                        take()
                    self.assertEqual(
                        s.ranges("X"),
                        [(T + (10 if mode == "lean_first" else 11), T + 18)],
                    )
                    self.assertEqual(
                        p.db.execute(
                            "SELECT id FROM income_originals ORDER BY id"
                        ).fetchall(),
                        [("5",), ("6",), ("7",)],
                    )

    def test_usdm_windows(self):
        width = 604800000
        calls = []

        class Source:
            account_id = "other"

            def verified_scope(self):
                return dict(venue="usdm", environment="paper", account=self.account_id)

            def readable(self, symbol):
                return dict(
                    self.verified_scope(),
                    symbol=symbol,
                    from_ms=T,
                    through_ms=T + 100 * width,
                )

            def income_page(self, q):
                return self.verified_scope(), request(q)

        def request(q):
            self.assertEqual((q["symbol"], q["incomeType"]), ("X", "FUNDING_FEE"))
            calls.append((q["startTime"] - T, q["endTime"] - T))
            if fail and q["startTime"] == T + width:
                raise ConnectionError()
            a = (q.get("page", 1) - 1) * q["limit"]
            return [
                dict(
                    symbol="X",
                    asset="USDT",
                    incomeType="FUNDING_FEE",
                    time=T + t,
                    tranId=i,
                    income="-.10",
                )
                for i, t in enumerate(times, 1)
                if q["startTime"] <= T + t <= q["endTime"]
            ][a : a + q["limit"]]

        source = Source()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, _, w, ad, _ = setup(root, "perp", "ok")
            with Portfolio(root, "perp", adapter=ad) as p:
                s = Segments(p)

                def take(end):
                    s.capture_usdm(source, "X", T, T + end, limit=2)

                fail = False
                times = [5] * 99
                with self.assertRaisesRegex(ValueError, "foreign USD-M"):
                    take(9)
                source.account_id = "acct"
                with self.assertRaisesRegex(ValueError, "budget"):
                    take(100 * width)
                self.assertEqual(calls, [])
                with self.assertRaisesRegex(ValueError, "page cap"):
                    take(9)
                self.assertEqual(len(calls), 50)
                self.assertEqual(s.ranges("X"), [])
                times = [width - 1, width]
                fail = True
                calls.clear()
                with self.assertRaises(ConnectionError):
                    take(width)
                self.assertEqual(calls, [(0, width - 1), (width, width)])
                self.assertEqual(s.ranges("X"), [(T, T + width - 1)])
                fail = False
                p.db.execute("BEGIN")
                take(width)
                self.assertTrue(p.db.in_transaction)
                self.assertEqual(s.ranges("X"), [(T, T + width)])
                p.db.rollback()
                self.assertEqual(s.ranges("X"), [(T, T + width - 1)])
                take(width)
                self.assertEqual(s.ranges("X"), [(T, T + width)])
                self.assertEqual(
                    [
                        json.loads(raw)["tranId"]
                        for raw, in p.db.execute(
                            "SELECT raw FROM income_originals ORDER BY ms"
                        )
                    ],
                    [1, 2],
                )
                w.query_funding = None
                self.assertFalse(p.resume(60))

    def test_usdm_serving_scope(self):
        for mode in ("range", "page", "switch", "reconnect"):
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                root = Path(tmp)
                _, _, _, ad, _ = setup(root, "perp", "ok")

                class Source:
                    scope = dict(venue="usdm", environment="paper", account="acct")
                    calls = 0

                    def verified_scope(self):
                        return self.scope.copy()

                    def readable(self, symbol):
                        bounds = dict(
                            self.scope,
                            symbol=symbol,
                            from_ms=T,
                            through_ms=T + 604800000,
                        )
                        if self.calls and mode == "range":
                            bounds["account"] = "other"
                        return bounds

                    def income_page(self, q):
                        self.calls += 1
                        serving = self.scope.copy()
                        if self.calls == 2:
                            if mode == "page":
                                serving["account"] = "other"
                            if mode == "switch":
                                self.scope["environment"] = "other"
                            if mode == "reconnect":
                                self.scope = serving.copy()
                        return serving, []

                source = Source()
                with Portfolio(root, "perp", adapter=ad) as p:
                    s = Segments(p)

                    def take():
                        s.capture_usdm(source, "X", T, T + 604800000)

                    if mode == "reconnect":
                        take()
                    else:
                        with self.assertRaises(ValueError):
                            take()
                    self.assertEqual(source.calls, 1 if mode == "range" else 2)
                    self.assertEqual(
                        s.ranges("X"),
                        (
                            []
                            if mode == "range"
                            else [(T, T + 604800000 - int(mode != "reconnect"))]
                        ),
                    )

    def test_standalone_commit(self):
        with TemporaryDirectory() as tmp:
            child = subprocess.run(
                [sys.executable, "-BP", str(Path(__file__).resolve()), tmp, "durable"]
            )
            self.assertEqual(child.returncode, 72)
            exercise(Path(tmp), "reopened")

    def test_nested(self):
        with TemporaryDirectory() as tmp:
            for phase in ["nested", "post"]:
                exercise(Path(tmp), phase)

    def test_interrupted(self):
        with TemporaryDirectory() as tmp:
            for phase in ["seed", "suffix"]:
                exercise(Path(tmp), phase)
            self.assertEqual(
                subprocess.run(
                    [sys.executable, "-BP", str(Path(__file__).resolve()), tmp, "crash"]
                ).returncode,
                71,
            )
            for phase in ["repair", "audit"]:
                exercise(Path(tmp), phase)

    def test_coverage(self):
        for phase in ["short", "limit"]:
            with TemporaryDirectory() as tmp:
                exercise(Path(tmp), phase)


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), sys.argv[2])
