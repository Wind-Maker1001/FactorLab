"""Short-lived C59 funding audit on a single-writer WAL Portfolio."""
from contextlib import closing, contextmanager, ExitStack
from functools import partial
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from funding_audit import inspect_portfolio, wallet_at_cut


def _reader(stack, writer):
    path = Path(writer.execute('PRAGMA database_list').fetchone()[2])
    db = stack.enter_context(closing(sqlite3.connect(
        path.as_uri() + '?mode=ro', uri=True, check_same_thread=False)))
    db.execute('BEGIN')
    return db


@contextmanager
def funding_snapshot(portfolio):
    """Enter on the writer thread between committed slots, with both writers idle.

    After entry the writer can resume. Run the yielded audit on one thread at
    a time and finish it before leaving the context. Separate WAL snapshots
    are not an atomic cross-database read without the idle interval.
    """
    with ExitStack() as stack:
        local = _reader(stack, portfolio.db)
        local.execute('SELECT max(seq) FROM events').fetchone()
        pool = portfolio.account
        account = SimpleNamespace(asset=pool.asset, market=pool.market,
                                  time=pool.time, remote_cursor=pool.remote_cursor)
        remote = _reader(stack, portfolio.venue.db)
        stamp, tail = remote.execute(
            'SELECT time, (SELECT coalesce(max(seq),0) FROM reports) FROM clock').fetchone()
        venue = SimpleNamespace(db=remote, time=stamp, report_tail=tail)
        yield partial(inspect_portfolio, SimpleNamespace(db=local, account=account, venue=venue,
                                                         wallet=wallet_at_cut(portfolio)))
