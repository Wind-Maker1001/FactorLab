"""Source-side history only. Not an independent membership or trading proof."""

import json
from contextlib import contextmanager
from decimal import Decimal
from funding_income import convert, _id


@contextmanager
def _savepoint(db):
    db.execute("SAVEPOINT income_capture")
    try:
        yield db
    except BaseException:
        db.execute("ROLLBACK TO income_capture")
        raise
    finally:
        db.execute("RELEASE income_capture")


class Segments:
    def __init__(self, portfolio):
        self.db = portfolio.db
        self.scope = json.loads(
            self.db.execute("SELECT body FROM events ORDER BY seq LIMIT 1").fetchone()[
                0
            ]
        )["adapter_scope"]
        if self.scope["venue"] != "usdm":
            raise ValueError("external USD-M required")
        with _savepoint(self.db):
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS income_originals(symbol TEXT, id TEXT, ms INTEGER, raw TEXT, PRIMARY KEY(symbol,id))"
            )
            self.db.execute(
                "CREATE INDEX IF NOT EXISTS income_time ON income_originals(symbol,ms)"
            )
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS income_segments(symbol TEXT, lo INTEGER, hi INTEGER, PRIMARY KEY(symbol,lo))"
            )

    def ranges(self, symbol):
        return self.db.execute(
            "SELECT lo,hi FROM income_segments WHERE symbol=? ORDER BY lo", (symbol,)
        ).fetchall()

    def capture_usdm(self, source, symbol, start, end, *, limit=1000):
        """Source verifies its current principal and binds each read to the serving account.

        readable(symbol) returns scoped inclusive bounds; income_page(params) returns
        (serving scope, raw list). Neither scope is inferred from the destination.
        Windows commit independently unless the caller owns a transaction.
        """

        def checked(scope):
            if scope != self.scope:
                raise ValueError("foreign USD-M source")

        def readable():
            checked(source.verified_scope())
            bounds = source.readable(symbol)
            checked(source.verified_scope())
            return bounds

        def fetch(_, params):
            checked(source.verified_scope())
            identity, rows = source.income_page(params)
            checked(identity)
            checked(source.verified_scope())
            if not isinstance(rows, list):
                raise ValueError("invalid income response")
            return [dict(identity, **row) for row in rows]

        width = 7 * 24 * 60 * 60 * 1000
        lo, hi = self._bounds(symbol, start, end, readable)
        if hi - lo >= 100 * width:
            raise ValueError("income window budget exceeded")
        for left in range(lo, hi + 1, width):
            right = min(left + width - 1, hi)
            if left != lo and self._bounds(symbol, left, right, readable) != (
                left,
                right,
            ):
                raise ValueError("readable window changed")
            self._capture(symbol, left, right, readable, fetch, limit, 50)

    def _bounds(self, symbol, start, end, readable):
        labels = dict(self.scope, symbol=symbol)
        scope = readable()
        if not scope or not labels.items() <= scope.items():
            raise ValueError("unknown or foreign retention scope")
        floor, ceiling = scope["from_ms"], scope["through_ms"]
        if any(type(n) is not int or n < 0 for n in (start, end, floor, ceiling)):
            raise ValueError("invalid UTC milliseconds")
        lo, hi = max(start, floor), min(end, ceiling)
        if lo > hi:
            raise ValueError("outside retained history")
        return lo, hi

    def capture(
        self, symbol, start, end, readable, fetch, *, limit=1000, max_pages=1000
    ):
        """Read trusted bounds on demand. fetch(labels, params) returns one raw list, never an aggregate."""
        lo, hi = self._bounds(symbol, start, end, readable)
        self._capture(symbol, lo, hi, readable, fetch, limit, max_pages)

    def _capture(self, symbol, lo, hi, readable, fetch, limit, max_pages):
        labels = dict(self.scope, symbol=symbol)
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("invalid page capacity")
        originals = {}

        def pages():
            cursor, number, replay = lo, 1, set()
            for _ in range(max_pages):
                params = dict(
                    symbol=symbol,
                    incomeType="FUNDING_FEE",
                    startTime=cursor,
                    endTime=hi,
                    limit=limit,
                )
                if number > 1:
                    params["page"] = number
                rows = fetch(labels.copy(), params)
                if not isinstance(rows, list) or len(rows) > limit:
                    raise ValueError("missing or invalid income page")
                floor, ceiling = self._bounds(symbol, lo, hi, readable)
                if floor > lo or ceiling < hi:
                    raise ValueError("readable window changed")
                previous = cursor
                keys = set()
                for row in rows:
                    if not labels.items() <= row.items():
                        raise ValueError("foreign income")
                    stamp = row["time"]
                    if type(stamp) is not int or not previous <= stamp <= hi:
                        raise ValueError("unordered or out-of-window income")
                    previous = stamp
                    key = _id(row["tranId"])
                    if key in keys or (key in originals and key not in replay):
                        raise ValueError("misaligned income page")
                    keys.add(key)
                    originals.setdefault(key, row)
                if not replay <= keys:
                    raise ValueError("missing inclusive boundary")
                yield rows
                if len(rows) < limit:
                    return
                if previous > cursor:
                    cursor, number = previous, 1
                    replay = {_id(r["tranId"]) for r in rows if r["time"] == cursor}
                else:
                    number += 1
                    replay = set()
            raise ValueError("income page cap exceeded")

        convert(labels["account"], symbol, pages(), start_ms=lo, end_ms=hi)
        with _savepoint(self.db) as db:
            for (key,) in db.execute(
                "SELECT id FROM income_originals WHERE symbol=? AND ms BETWEEN ? AND ?",
                (symbol, lo, hi),
            ):
                if key not in originals:
                    raise ValueError("missing pinned income")
            for key, row in originals.items():
                old = db.execute(
                    "SELECT raw FROM income_originals WHERE symbol=? AND id=?",
                    (symbol, key),
                ).fetchone()
                if old:
                    prior = json.loads(old[0])
                    if prior["time"] != row["time"] or Decimal(
                        prior["income"]
                    ) != Decimal(row["income"]):
                        raise ValueError("conflicting pinned income")
                else:
                    db.execute(
                        "INSERT INTO income_originals VALUES(?,?,?,?)",
                        (symbol, key, row["time"], json.dumps(row)),
                    )
            for left, right in self.ranges(symbol):
                if left <= hi + 1 and right >= lo - 1:
                    db.execute(
                        "DELETE FROM income_segments WHERE symbol=? AND lo=?",
                        (symbol, left),
                    )
                    lo, hi = min(lo, left), max(hi, right)
            db.execute("INSERT INTO income_segments VALUES(?,?,?)", (symbol, lo, hi))
