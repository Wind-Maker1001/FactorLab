"""Shared public-history admission; waits belong to background collection workers."""
from collections import deque
from threading import Condition, Lock, get_ident
from time import time

from factorlab.errors import DataQualityError


HISTORY_PATHS = frozenset({'/fapi/v1/klines', '/fapi/v1/fundingRate', '/fapi/v1/premiumIndex'})


def history_weight(path, params):
    if path == '/fapi/v1/fundingRate':
        return 0
    if path == '/fapi/v1/premiumIndex':
        return 1 if params.get('symbol') else 10
    limit = params.get('limit', 500)
    if type(limit) is not int or not 1 <= limit <= 1500:
        raise DataQualityError('invalid Kline admission limit')
    return 1 if limit < 100 else 2 if limit < 500 else 5 if limit <= 1000 else 10


class PublicHistoryAdmission:
    def __init__(self, *, clock=time):
        self.clock = clock
        self.condition = Condition()
        self.initialization = Lock()
        self.limits = {}
        self.header_names = {}
        self.windows = {}
        self.funding = deque()
        self.funding_db = None
        self.pending = {}
        self.stopped = False
        self.exchange_offset = 0.0

    def persist_funding(self, path):
        """Bind the owner's shared IP funding quota before collection starts."""
        import sqlite3
        with self.condition:
            self.funding_db = sqlite3.connect(path, check_same_thread=False)
            self.funding_db.execute('CREATE TABLE IF NOT EXISTS funding_requests (reserved_at REAL NOT NULL)')
            self.funding_db.execute('CREATE INDEX IF NOT EXISTS funding_requests_time '
                                    'ON funding_requests(reserved_at)')
            self.funding_db.commit()

    def _reserve_funding(self, now):
        if self.funding_db is None:
            while self.funding and self.funding[0] <= now - 300:
                self.funding.popleft()
            if len(self.funding) >= 500:
                return self.funding[0] + 300 - now
            self.funding.append(now)
            return 0.0
        # DELETE opens the write transaction before reading available capacity.
        with self.funding_db:
            self.funding_db.execute('DELETE FROM funding_requests WHERE reserved_at<=?', (now - 300,))
            count, first = self.funding_db.execute(
                'SELECT count(*),min(reserved_at) FROM funding_requests').fetchone()
            if count >= 500:
                return first + 300 - now
            self.funding_db.execute('INSERT INTO funding_requests VALUES(?)', (now,))
        return 0.0

    def configure(self, info):
        units = {'SECOND': 1, 'MINUTE': 60, 'HOUR': 3600, 'DAY': 86400}
        limits, names = {}, {}
        for row in info['rateLimits']:
            if row['rateLimitType'] != 'REQUEST_WEIGHT':
                continue
            count, maximum = row['intervalNum'], row['limit']
            if (row['interval'] not in units or type(count) is not int or count <= 0
                    or type(maximum) is not int or maximum <= 0):
                raise DataQualityError('invalid exchange request-weight limit')
            period = units[row['interval']] * count
            limits[period] = min(limits.get(period, maximum), maximum)
            names[period] = f"x-mbx-used-weight-{count}{row['interval'][0].lower()}"
        if not limits:
            raise DataQualityError('exchange request-weight limits unavailable')
        with self.condition:
            self.limits, self.header_names = limits, names
            self.condition.notify_all()

    def ensure_configured(self, reader):
        with self.initialization:
            if not self.limits:
                self.configure(reader.request('GET', '/fapi/v1/exchangeInfo', signed=False))

    def observe(self, path, headers, *, exchange_now=None):
        # Binance explicitly excludes bookTicker headers from accurate weight accounting.
        if path == '/fapi/v1/ticker/bookTicker':
            return
        with self.condition:
            if path in HISTORY_PATHS:
                self.pending.pop(get_ident(), None)
            outstanding = sum(self.pending.values())
            if exchange_now is not None:
                self.exchange_offset = exchange_now - self.clock()
            now = self.clock() + self.exchange_offset
            for period in self.limits:
                name = self.header_names[period]
                raw = next((value for key, value in headers.items() if key.lower() == name), None)
                if raw is None:
                    continue
                try:
                    used = int(raw)
                except (TypeError, ValueError) as error:
                    raise DataQualityError('invalid exchange weight header') from error
                if used < 0:
                    raise DataQualityError('invalid exchange weight header')
                epoch = int(now // period)
                saved_epoch, saved = self.windows.get(period, (epoch, 0))
                self.windows[period] = (epoch, max(saved if saved_epoch == epoch else 0, used + outstanding))
            self.condition.notify_all()

    def reserve(self, path, params, *, now=None):
        """Return a delay without consuming quota, or atomically reserve and return zero."""
        with self.condition:
            now = self.clock() + self.exchange_offset if now is None else now
            weight = history_weight(path, params)
            delay = 0.0
            for period, maximum in self.limits.items():
                if weight > maximum:
                    raise DataQualityError('history request exceeds exchange weight limit')
                epoch = int(now // period)
                saved_epoch, used = self.windows.get(period, (epoch, 0))
                used = used if saved_epoch == epoch else 0
                if used + weight > maximum:
                    delay = max(delay, (epoch + 1) * period - now)
            if delay:
                return delay
            if path == '/fapi/v1/fundingRate':
                delay = self._reserve_funding(now)
                if delay:
                    return delay
            for period in self.limits:
                epoch = int(now // period)
                saved_epoch, used = self.windows.get(period, (epoch, 0))
                self.windows[period] = (epoch, (used if saved_epoch == epoch else 0) + weight)
            return 0.0

    def wait(self, path, params):
        with self.condition:
            while not self.stopped:
                delay = self.reserve(path, params)
                if not delay:
                    self.pending[get_ident()] = history_weight(path, params)
                    return
                self.condition.wait(delay)
            from .demo_market_feed import FeedPaused
            raise FeedPaused('MARKET_COLLECTION_STOPPED')

    def release(self, path):
        if path in HISTORY_PATHS:
            with self.condition:
                self.pending.pop(get_ident(), None)

    def reopen(self):
        with self.condition:
            self.stopped = False
            self.condition.notify_all()

    def close(self):
        with self.condition:
            self.stopped = True
            self.condition.notify_all()
            if self.funding_db is not None:
                self.funding_db.close()
                self.funding_db = None
