"""Restart-safe backoff for exact historical candle acquisition requests."""
from datetime import datetime, timedelta


class BarAcquisition:
    def __init__(self, store):
        self.store = store
        store.db.execute('CREATE TABLE IF NOT EXISTS demo_instance_bar_acquisition ('
            'symbol TEXT NOT NULL, interval_seconds INTEGER NOT NULL, '
            'after_ms INTEGER NOT NULL, request_limit INTEGER NOT NULL, '
            'attempts INTEGER NOT NULL, next_attempt_at TEXT NOT NULL, '
            'last_outcome TEXT NOT NULL, PRIMARY KEY(symbol,interval_seconds))')

    def status(self, symbol, seconds):
        row = self.store.db.execute('SELECT after_ms,request_limit,attempts,next_attempt_at,last_outcome '
            'FROM demo_instance_bar_acquisition WHERE symbol=? AND interval_seconds=?',
            (symbol, seconds)).fetchone()
        if row is None:
            return None
        after, limit, attempts, retry_at, outcome = row
        return dict(after_ms=after, request_limit=limit, attempts=attempts,
                    next_attempt_at=retry_at, last_outcome=outcome)

    def ready(self, symbol, seconds, after, limit, now):
        state = self.status(symbol, seconds)
        return (state is None or (state['after_ms'], state['request_limit']) != (after, limit)
                or now >= datetime.fromisoformat(state['next_attempt_at']))

    def complete(self, symbol, seconds, after, limit, now, outcome):
        with self.store.transaction():
            if outcome == 'RETURNED':
                self.store.db.execute('DELETE FROM demo_instance_bar_acquisition '
                    'WHERE symbol=? AND interval_seconds=?', (symbol, seconds))
                return
            previous = self.status(symbol, seconds)
            attempts = (previous['attempts'] if previous is not None
                        and (previous['after_ms'], previous['request_limit']) == (after, limit) else 0) + 1
            delay = min(900, 60 * 2 ** min(attempts - 1, 4))
            self.store.db.execute('INSERT INTO demo_instance_bar_acquisition VALUES(?,?,?,?,?,?,?) '
                'ON CONFLICT(symbol,interval_seconds) DO UPDATE SET '
                'after_ms=excluded.after_ms,request_limit=excluded.request_limit,attempts=excluded.attempts, '
                'next_attempt_at=excluded.next_attempt_at,last_outcome=excluded.last_outcome',
                (symbol, seconds, after, limit, attempts, (now + timedelta(seconds=delay)).isoformat(), outcome))
