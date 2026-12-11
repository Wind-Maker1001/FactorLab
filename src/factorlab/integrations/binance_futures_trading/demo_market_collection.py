"""Unsigned book acquisition without consumer or SQLite access."""
from collections import deque
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from threading import Condition, Event, Thread
from time import monotonic
from types import MappingProxyType

from .demo_market_feed import FeedPaused, MAX_QUOTE_GAP_SECONDS, SYMBOL
from .observability import RequestCounts

METADATA_REFRESH_SECONDS = 300
METADATA_REFRESH_AHEAD_SECONDS = 60


@dataclass(frozen=True)
class FundingAcquisition:
    after: int | None
    before: int | None
    kinds: frozenset
    observations: list
    through: int

    def __iter__(self):
        return iter(self.observations)


class CollectionRequests(RequestCounts):
    """Reserve shared budgets before IO; merge diagnostics only on the owner."""
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.admission_lock = owner.admission_lock
        self.market_admission = owner.market_admission
        self.pending = deque()
        self.books = deque()
        self.clocks = deque()

    def admit_public_history(self, method, path, params):
        from .market_admission import HISTORY_PATHS
        if method == 'GET' and path in HISTORY_PATHS:
            self.market_admission.wait(path, params)

    def before_request(self, source, method, path):
        if method != 'GET' or path not in {'/fapi/v1/ticker/bookTicker', '/fapi/v1/time', '/fapi/v1/klines',
                                             '/fapi/v1/fundingRate', '/fapi/v1/premiumIndex',
                                             '/fapi/v1/exchangeInfo'}:
            raise FeedPaused('INVALID_COLLECTION_REQUEST')
        if len(self.pending) >= 1500:
            raise FeedPaused('MARKET_TELEMETRY_OVERFLOW')
        self.owner.before_request(source, method, path)

    def record(self, source, method, path, seconds, error, weights, *, status=None):
        self.pending.append((source, method, path, seconds, error, dict(weights), status))

    def clock_event(self, source, kind, details):
        if len(self.clocks) >= 1500:
            raise FeedPaused('MARKET_TELEMETRY_OVERFLOW')
        self.clocks.append((source, kind, dict(details)))

    def acquired(self, receipt, previous):
        with self.admission_lock:
            if len(self.books) >= 1500:
                raise FeedPaused('MARKET_TELEMETRY_OVERFLOW')
            self.books.append(dict(symbol=receipt.payload['symbol'], sequence=receipt.sequence,
                market_ms=receipt.payload['time'], received_monotonic=receipt.received_monotonic,
                received_gap_seconds=(receipt.received_monotonic - previous.received_monotonic
                    if previous is not None else None),
                market_gap_seconds=((receipt.payload['time'] - previous.payload['time']) / 1000
                    if previous is not None else None)))

    def drain(self):
        with self.admission_lock:
            while self.clocks:
                self.owner.clock_event(*self.clocks.popleft())
            while self.books:
                self.owner.clock_event('collection', 'book_acquired', self.books.popleft())
            phase = self.owner.phase
            self.owner.phase = 'collection'
            try:
                while self.pending:
                    source, method, path, seconds, error, weights, status = self.pending.popleft()
                    self.owner[method] += 1
                    self.owner.record(source, method, path, seconds, error, weights, status=status)
            finally:
                self.owner.phase = phase


def collection_client(requests, factory):
    telemetry = CollectionRequests(requests)
    return factory(telemetry), telemetry


@dataclass(frozen=True)
class BookReceipt:
    payload: object
    received_monotonic: float
    sequence: int


class DemoBookCollection:
    """Coalesce books while retaining every observed continuity failure.

    Only the owner may consume receipts or clear an acknowledged interruption.
    The reader must be a dedicated unsigned client, never the session client.
    """
    def __init__(self, reader, *, poll_seconds, clock=monotonic, on_acquired=None,
                 exchange_time=None, symbol=SYMBOL):
        from factorlab.integrations.binance.market import symbol_name
        self.symbol = symbol_name(symbol)
        if poll_seconds <= 0:
            raise ValueError('positive collection interval required')
        self.reader, self.poll_seconds, self.clock = reader, poll_seconds, clock
        self.on_acquired = on_acquired
        self._condition = Condition()
        self._stop = Event()
        self._demand = Event()
        self._receipt = None
        self._failure = None
        self._sequence = 0
        self._thread = None
        self._previous = None
        self.exchange_time = exchange_time

    def _validate_time(self, market_ms):
        if self.exchange_time is not None:
            reading = self.exchange_time(allow_refresh=False)
            if reading.lower_ms < market_ms <= reading.upper_ms:
                self.reader._calibrate_demo()
                reading = self.exchange_time(allow_refresh=False)
            if market_ms > reading.lower_ms or reading.upper_ms - market_ms > 5000:
                raise FeedPaused('STALE_OR_FUTURE_QUOTE', details=dict(
                    stage='book_collection', symbol=self.symbol, quote_ms=market_ms,
                    lower_ms=reading.lower_ms, upper_ms=reading.upper_ms,
                    observed_monotonic=reading.observed_monotonic, max_age_ms=5000))

    def start(self):
        self._thread = Thread(target=self._run, name='demo-book-get')
        self._thread.start()

    def _run(self):
        while not self._stop.is_set():
            try:
                if self.exchange_time is not None:
                    self.exchange_time(min_valid_seconds=5)
                payload = self.reader.request('GET', '/fapi/v1/ticker/bookTicker',
                    {'symbol': self.symbol}, signed=False)
                received = self.clock()
                if (not isinstance(payload, dict) or type(payload.get('time')) is not int
                        or payload.get('symbol') != self.symbol):
                    raise FeedPaused('INVALID_BOOK')
                try:
                    bid, ask = Decimal(payload['bidPrice']), Decimal(payload['askPrice'])
                except (KeyError, TypeError, ValueError, InvalidOperation) as error:
                    raise FeedPaused('INVALID_BOOK') from error
                if not bid.is_finite() or not ask.is_finite() or not 0 < bid <= ask:
                    raise FeedPaused('INVALID_BOOK')
                self._validate_time(payload['time'])
                with self._condition:
                    previous = self._previous
                    if previous is not None and payload['time'] < previous.payload['time']:
                        raise FeedPaused('QUOTE_TIME_REGRESSION')
                    if previous is not None and (
                            received - previous.received_monotonic > MAX_QUOTE_GAP_SECONDS
                            or payload['time'] - previous.payload['time'] > MAX_QUOTE_GAP_SECONDS * 1000):
                        self._failure = self._failure or FeedPaused('R13_QUOTE_GAP')
                    self._sequence += 1
                    receipt = BookReceipt(MappingProxyType(dict(payload)), received, self._sequence)
                    self._receipt = self._previous = receipt
                    self._condition.notify_all()
                if self.on_acquired is not None:
                    self.on_acquired(receipt, previous)
            except Exception as error:
                with self._condition:
                    self._failure = self._failure or error
                    self._condition.notify_all()
                # The owner acknowledges the failure before acquisition resumes.
                with self._condition:
                    self._condition.wait_for(lambda: self._failure is None or self._stop.is_set())
                self._stop.wait(max(self.poll_seconds, getattr(error, 'retry_after', None) or 0))
                continue
            self._demand.wait(self.poll_seconds)
            self._demand.clear()

    def check(self):
        with self._condition:
            if self._failure is not None:
                error, self._failure = self._failure, None
                self._condition.notify_all()
                raise error

    def receive(self, *, after, market_after=0):
        self._demand.set()
        with self._condition:
            ready = self._condition.wait_for(lambda: self._failure is not None or self._stop.is_set()
                or (self._receipt is not None and self._receipt.received_monotonic >= after
                    and self._receipt.payload['time'] >= market_after),
                timeout=self.reader.timeout + self.poll_seconds)
            if self._failure is not None:
                error, self._failure = self._failure, None
                self._condition.notify_all()
                raise error
            if not ready or self._stop.is_set():
                raise FeedPaused('MARKET_COLLECTION_UNAVAILABLE')
            return self._receipt

    def peek_recent(self, at):
        """Return without waiting so another symbol's reader cannot stall the owner."""
        self._demand.set()
        with self._condition:
            if self._failure is not None:
                error, self._failure = self._failure, None
                self._condition.notify_all()
                raise error
            receipt = self._receipt
            if (self._stop.is_set() or receipt is None
                    or at - receipt.received_monotonic > min(self.poll_seconds, 2)):
                raise FeedPaused('MARKET_COLLECTION_UNAVAILABLE')
            self._validate_time(receipt.payload['time'])
            return receipt

    def receive_recent(self, at, *, market_after=0):
        return self.receive(after=at - min(self.poll_seconds, 2), market_after=market_after)

    def request_stop(self):
        self._stop.set()
        self._demand.set()
        with self._condition:
            self._condition.notify_all()

    def close(self):
        self.request_stop()
        if self._thread is not None:
            self._thread.join(timeout=self.reader.timeout + self.poll_seconds)
            if self._thread.is_alive():
                raise FeedPaused('MARKET_COLLECTION_SHUTDOWN_TIMEOUT')


class DemoSymbolCollections:
    """Dedicated unsigned readers; only the Execute owner drains their receipts."""
    def __init__(self, session_client, requests, factory, *, poll_seconds, quota_path=None):
        from contextlib import ExitStack
        requests.market_admission.reopen()
        if quota_path is not None:
            requests.market_admission.persist_funding(quota_path)
        self.session_client, self.requests, self.factory = session_client, requests, factory
        self.poll_seconds = poll_seconds
        self.collections = {}
        self.book_demand_at = {}
        self.retiring = []
        self.shared_books = set()
        self.telemetry = {}
        self.bar_readers, self.bar_jobs = {}, {}
        self.bar_requests = {}
        self.funding_due = {}
        self.instrument_rows = {}
        self.metadata_observed_at = None
        self.metadata_due = 0.
        self.observation_symbols = set()
        self.stack = ExitStack()
        from concurrent.futures import ThreadPoolExecutor
        self.executor = self.stack.enter_context(ThreadPoolExecutor(
            max_workers=4, thread_name_prefix='demo-market'))
        self.stack.callback(self.requests.market_admission.close)

    def share_book(self, collection, telemetry):
        """Borrow the supervisor's primary reader without taking its lifecycle."""
        symbol = collection.symbol
        previous = self.collections.get(symbol)
        if previous is not None and symbol not in self.shared_books:
            previous.request_stop()
            self.retiring.append((previous, self.telemetry[symbol]))
        self.collections[symbol], self.telemetry[symbol] = collection, telemetry
        self.shared_books.add(symbol)

    def require(self, symbols):
        from factorlab.integrations.binance.market import symbol_name
        for offered in sorted(symbols):
            symbol = symbol_name(offered)
            self.book_demand_at[symbol] = monotonic()
            if symbol in self.collections:
                continue
            reader, telemetry = collection_client(self.requests, self.factory)
            reader.share_demo_clock(self.session_client)
            collection = DemoBookCollection(reader, poll_seconds=self.poll_seconds,
                clock=reader.monotonic, on_acquired=telemetry.acquired,
                exchange_time=reader.demo_time, symbol=symbol)
            self.collections[symbol], self.telemetry[symbol] = collection, telemetry
            collection.start()

    def observe(self, symbols, *, book_symbols=None):
        """Refresh public metadata off-owner and share demanded book readers.

        Metadata is a current Demo observation, not an account/order admission
        grant or a declaration of the contract's intraday trading hours.
        """
        from factorlab.integrations.binance.market import symbol_name
        demanded = {symbol_name(symbol) for symbol in symbols}
        if demanded - self.observation_symbols:
            self.metadata_due = 0.
        self.observation_symbols = demanded
        if self.observation_symbols and monotonic() >= self.metadata_due - METADATA_REFRESH_AHEAD_SECONDS:
            rows = self._collect(('exchangeInfo',), self._read_instruments,
                                 tuple(sorted(self.observation_symbols)))
            if rows is not None:
                self.instrument_rows, observed_at, acquired_at = rows
                self.metadata_observed_at = observed_at
                self.metadata_due = acquired_at + METADATA_REFRESH_SECONDS
        books = self.observation_symbols if book_symbols is None else set(book_symbols)
        active = {symbol for symbol in books
                  if self.instrument_rows.get(symbol, {}).get('status') == 'TRADING'}
        self.require(active)
        for telemetry in self.telemetry.values():
            telemetry.drain()
        for symbol, demanded_at in tuple(self.book_demand_at.items()):
            if symbol not in self.shared_books and monotonic() - demanded_at >= 60:
                collection = self.collections.pop(symbol)
                collection.request_stop()
                self.retiring.append((collection, self.telemetry.pop(symbol)))
                del self.book_demand_at[symbol]
        retired = []
        for collection, telemetry in self.retiring:
            if collection._thread.is_alive():
                retired.append((collection, telemetry))
            else:
                telemetry.drain()
        self.retiring = retired

    @staticmethod
    def _read_instruments(reader, symbols):
        from datetime import datetime, timezone
        from factorlab.errors import DataQualityError
        info = reader.request('GET', '/fapi/v1/exchangeInfo', signed=False)
        observed_at, acquired_at = datetime.now(timezone.utc).isoformat(), monotonic()
        reader.requests.market_admission.configure(info)
        rows = {}
        for row in info['symbols']:
            symbol = row['symbol']
            if symbol in rows:
                raise DataQualityError('duplicate exchangeInfo contract identity')
            if symbol in symbols:
                rows[symbol] = row
        return rows, observed_at, acquired_at

    def projection(self):
        """Bounded, credential-free health payload; never waits or performs IO."""
        quotes, instruments, unavailable = {}, {}, {}
        fresh = monotonic() < self.metadata_due
        for symbol in sorted(self.observation_symbols):
            row = self.instrument_rows.get(symbol)
            if row is None:
                unavailable[symbol] = 'SYMBOL_UNAVAILABLE'
                continue
            instruments[symbol] = {key: row.get(key) for key in (
                'symbol', 'contractType', 'underlyingType', 'status', 'quoteAsset',
                'marginAsset', 'filters', 'orderTypes', 'timeInForce')}
            if not fresh or row['status'] != 'TRADING':
                unavailable[symbol] = 'STALE_METADATA' if not fresh else row['status']
                continue
            collection = self.collections.get(symbol)
            if collection is None:
                unavailable[symbol] = 'MARKET_COLLECTION_UNAVAILABLE'
                continue
            # Publication must not acknowledge failures owned by execution.
            with collection._condition:
                receipt = collection._receipt
                if collection._failure is not None or receipt is None or collection._stop.is_set():
                    unavailable[symbol] = 'MARKET_COLLECTION_UNAVAILABLE'
                else:
                    quotes[symbol] = dict(receipt.payload)
        return dict(source='BINANCE_USDM_DEMO_REST',
                    metadata_observed_at=self.metadata_observed_at,
                    contract_hours='UNVERIFIED', instruments=instruments,
                    quotes=quotes, unavailable=unavailable)

    def bars(self, symbol, interval, *, after, history_limit):
        """Schedule or collect one page without waiting on another symbol's GET."""
        return self._collect((symbol, interval), self._read_bars, symbol, interval, after, history_limit)

    def funding(self, symbol, *, after, before=None,
                kinds=frozenset({'funding_settlement', 'funding_forecast'}), limit=1000):
        key = symbol, 'funding'
        if key not in self.bar_jobs and monotonic() < self.funding_due.get(symbol, 0):
            return None
        try:
            return self._collect(key, self._funding_acquisition,
                                 symbol, after, before, frozenset(kinds), limit)
        finally:
            if key not in self.bar_jobs:
                self.funding_due[symbol] = monotonic() + 60

    def _collect(self, key, read, *args):
        if key not in self.bar_readers:
            reader, telemetry = collection_client(self.requests, self.factory)
            reader.share_demo_clock(self.session_client)
            self.bar_readers[key] = reader, telemetry, self.executor
        reader, telemetry, executor = self.bar_readers[key]
        telemetry.drain()
        job = self.bar_jobs.get(key)
        if job is None:
            self.bar_requests[key] = args
            self.bar_jobs[key] = executor.submit(self._read_admitted, read, reader, *args)
            return None
        if not job.done():
            return None
        del self.bar_jobs[key]
        requested = self.bar_requests.pop(key)
        if requested != args:
            # A completed superseded range must never answer the current request.
            self.bar_requests[key] = args
            self.bar_jobs[key] = executor.submit(self._read_admitted, read, reader, *args)
            return None
        return job.result()

    def _read_admitted(self, read, reader, *args):
        if read != self._read_instruments:
            self.requests.market_admission.ensure_configured(reader)
        return read(reader, *args)

    @staticmethod
    def _funding_acquisition(reader, symbol, after, before, kinds, limit):
        through = before if before is not None else int(reader.demo_time(min_valid_seconds=5).lower_ms)
        return FundingAcquisition(after, before, kinds,
            DemoSymbolCollections._read_funding(reader, symbol, after, kinds, limit, before=through),
            through)

    @staticmethod
    def _read_funding(reader, symbol, after, kinds, limit, *, before=None):
        from datetime import datetime, timezone
        from .demo_market_feed import SOURCE, timestamp

        rows, forecast, settlement_receipts = [], None, {}
        if 'funding_settlement' in kinds:
            params = dict(symbol=symbol, limit=min(limit, 200))
            if after is not None:
                params['startTime'] = after
                params['endTime'] = int(reader.demo_time(min_valid_seconds=5).lower_ms)
            if before is not None:
                params['endTime'] = before
            for _ in range(100):
                page = reader.request('GET', '/fapi/v1/fundingRate', params, signed=False)
                received = datetime.now(timezone.utc)
                if not isinstance(page, list) or len(page) > params['limit']:
                    raise FeedPaused('INVALID_FUNDING_SETTLEMENT')
                previous_time = params.get('startTime', 0) - 1
                for row in page:
                    time_ms = row.get('fundingTime')
                    if (type(time_ms) is not int or time_ms <= previous_time
                            or 'endTime' in params and time_ms > params['endTime']):
                        raise FeedPaused('INVALID_FUNDING_SETTLEMENT')
                    previous_time = time_ms
                    settlement_receipts[time_ms] = received
                if after is None:
                    rows = page + rows
                    if len(page) < params['limit'] or len(rows) >= limit:
                        rows = rows[-limit:]
                        break
                    params['endTime'] = page[0]['fundingTime'] - 1
                    params['limit'] = min(200, limit - len(rows))
                else:
                    rows.extend(page)
                    if len(page) < params['limit'] or previous_time >= params['endTime']:
                        break
                    params['startTime'] = previous_time + 1
            else:
                raise FeedPaused('FUNDING_HISTORY_PAGE_BUDGET')
        if 'funding_forecast' in kinds:
            forecast = reader.request('GET', '/fapi/v1/premiumIndex', dict(symbol=symbol), signed=False)
            forecast_received = datetime.now(timezone.utc)
            if not isinstance(forecast, dict):
                raise FeedPaused('INVALID_FUNDING_FORECAST')
        reading = reader.demo_time(min_valid_seconds=5)
        observed_at = timestamp(int(reading.upper_ms))
        observations = []
        previous = None
        for row in rows:
            if row['symbol'] != symbol or type(row['fundingTime']) is not int:
                raise FeedPaused('INVALID_FUNDING_IDENTITY')
            effective_at = timestamp(row['fundingTime'])
            rate, mark = Decimal(row['fundingRate']), Decimal(row['markPrice'])
            if (not rate.is_finite() or not mark.is_finite() or mark <= 0
                    or effective_at > observed_at
                    or previous is not None and effective_at <= previous):
                raise FeedPaused('INVALID_FUNDING_SETTLEMENT')
            previous = effective_at
            event_id = symbol + ':' + str(row['fundingTime'])
            observations.append(dict(kind='funding_settlement', event_id=event_id,
                observed_at=observed_at, received_at=settlement_receipts[row['fundingTime']],
                effective_at=effective_at, source=SOURCE,
                payload=dict(event_id=event_id, funding_rate=rate, mark_price=mark,
                    source_endpoint='/fapi/v1/fundingRate',
                    settlement_time=effective_at, income_type=None)))
        if forecast is not None:
            if forecast['symbol'] != symbol or type(forecast['time']) is not int:
                raise FeedPaused('INVALID_FUNDING_FORECAST')
            rate, mark = Decimal(forecast['lastFundingRate']), Decimal(forecast['markPrice'])
            if (not rate.is_finite() or not mark.is_finite() or mark <= 0
                    or timestamp(forecast['time']) > observed_at):
                raise FeedPaused('INVALID_FUNDING_FORECAST')
            index = Decimal(forecast['indexPrice']) if 'indexPrice' in forecast else None
            if index is not None and (not index.is_finite() or index <= 0):
                raise FeedPaused('INVALID_INDEX_PRICE')
            observations.append(dict(kind='funding_forecast',
                event_id=symbol + ':' + str(forecast['time']), observed_at=observed_at,
                received_at=forecast_received,
                effective_at=timestamp(forecast['nextFundingTime']), source=SOURCE,
                payload=dict(funding_rate=rate, mark_price=mark, index_price=index,
                    source_endpoint='/fapi/v1/premiumIndex',
                    next_settlement_at=timestamp(forecast['nextFundingTime']),
                    exchange_observed_at=timestamp(forecast['time']))))
        return observations

    @staticmethod
    def _read_bars(reader, symbol, interval, after, history_limit):
        from .demo_market_feed import INTERVALS, read_closed_bars, timestamp
        width = INTERVALS[interval] * 1000
        reading = reader.demo_time(min_valid_seconds=5)
        server = int(reading.lower_ms)
        boundary = server // width * width
        from datetime import datetime, timezone
        start = boundary - history_limit * width if after is None else after
        end = min(boundary, start + history_limit * width)
        bars = []
        while start < end:
            page_boundary = min(end, start + 499 * width)
            page, _, _ = read_closed_bars(reader, symbol=symbol, interval=interval,
                start=start, page_boundary=page_boundary, server=server,
                receipt_clock=lambda: datetime.now(timezone.utc),
                availability_clock=lambda: timestamp(int(reader.demo_time(min_valid_seconds=5).lower_ms)))
            bars.extend(page)
            start = page_boundary
        return bars

    def book(self, symbol):
        collection = self.collections[symbol]
        self.telemetry[symbol].drain()
        return dict(collection.peek_recent(collection.clock()).payload)

    def close(self):
        for symbol, collection in self.collections.items():
            if symbol not in self.shared_books:
                collection.close()
        for collection, telemetry in self.retiring:
            collection.close()
            telemetry.drain()
        self.stack.close()
        for telemetry in self.telemetry.values():
            telemetry.drain()
        for _, telemetry, _ in self.bar_readers.values():
            telemetry.drain()
