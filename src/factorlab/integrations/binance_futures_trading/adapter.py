"""Persistent offline execution adapter implementing the shared one-way contract."""
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from math import ceil, floor

from factorlab.errors import DataQualityError
from factorlab.integrations.binance.market import _decimal, symbol_name
from factorlab.trading import FundingEvent, OrderEvent, OrderSnapshot, OrderStatus as S, Side
from factorlab.trading.contracts import TERMINAL, OrderExecution, funding_event_id, funding_identity_key, utc
from factorlab.trading.state import OrderRecord, advance, unknown
from factorlab.trading.storage import dumps, decode

from .account import AccountFacts, instant
from .protocol import (
    Environment, ExchangeError, OutcomeUnknown, SafetyBlocked, OfflineTransport,
    AccountReadExpired, AccountReadWindow, ReadOnlyNetworkTransport, TimeCalibrationError,
    credential_account_id,
)
from .recovery import (
    INCOME_MAX_PAGES, INCOME_PAGE_LIMIT, MAX_QUERY_WINDOW_MS, OrderRecoveryClass, OrderRecoveryConfig,
    account_baseline, audit_due, audit_history, baseline_deltas, canonical_tran_id, classify_orders,
    ensure_global_state, fetch_income_paginated, fetch_user_trades_paginated,
    init_recovery_schema, load_state, mark_order_unarchived, order_consistency_rows,
    recovery_status, save_state, validate_income_row,
    sync_order_recovery_on_apply, sync_order_recovery_on_save,
)
from .rules import order_parameters

ACCOUNT_READ_SECONDS = 5
ACCOUNT_PATH = '/fapi/v3/account'
POSITION_RISK_PATH = '/fapi/v3/positionRisk'
OPEN_ORDERS_PATH = '/fapi/v1/openOrders'
ACCOUNT_PATHS = (ACCOUNT_PATH, POSITION_RISK_PATH, '/fapi/v1/positionSide/dual',
                 OPEN_ORDERS_PATH, '/fapi/v1/symbolConfig')
_RECOVERY_READS = {ACCOUNT_PATH: 'account', POSITION_RISK_PATH: 'position_risk',
                   OPEN_ORDERS_PATH: 'open_orders'}
ACCOUNT_PERMISSION_PATH = '/fapi/v2/account'
QUANTITATIVE_PATH = '/fapi/v1/apiTradingStatus'

INCOME_MAX_WINDOW_MS = 7 * 24 * 60 * 60 * 1000
INCOME_OVERLAP_MS = 60 * 60 * 1000
INCOME_MAX_WINDOWS = 100
SUPPORTED_FUNDING_ASSETS = frozenset({'USDT'})


ZERO = Decimal('0')
STATUS = {'NEW': S.SUBMITTED, 'PARTIALLY_FILLED': S.PARTIALLY_FILLED, 'FILLED': S.FILLED,
          'CANCELED': S.CANCELED, 'REJECTED': S.REJECTED, 'EXPIRED': S.CANCELED,
          'EXPIRED_IN_MATCH': S.CANCELED}


@dataclass(frozen=True)
class IncomeWindowResult:
    """Verified, bounded and paginated /fapi/v1/income window read."""
    start_ms: int
    end_ms: int
    rows: tuple[dict, ...]
    windows: int
    pages: int
    symbol: str | None = None
    income_type: str | None = None
    complete: bool = True


@dataclass(frozen=True)
class FundingSyncResult:
    """Authoritative funding synchronization result with persisted coverage."""
    start_ms: int
    end_ms: int
    covered_from_ms: int
    covered_through_ms: int
    events: tuple[FundingEvent, ...]
    newly_recorded: tuple[FundingEvent, ...]
    windows: int
    pages: int
    complete: bool = True


def _to_ms(value):
    if isinstance(value, datetime):
        utc(value)
        milliseconds = int(round(value.timestamp() * 1000))
        if milliseconds < 0:
            raise DataQualityError('invalid income timestamp bound')
        return milliseconds
    if type(value) is int and value >= 0:
        return value
    raise DataQualityError('invalid income timestamp bound')


def _funding_event_from_row(account_id, row):
    time_ms, income_type, amount, asset, symbol, tran_id, trade_id, sanitized = validate_income_row(row)
    if income_type != 'FUNDING_FEE':
        raise DataQualityError(f'unexpected non-funding incomeType: {income_type}')
    if asset not in SUPPORTED_FUNDING_ASSETS:
        raise DataQualityError(f'unsupported funding asset: {asset}')
    metadata = {'endpoint': '/fapi/v1/income'}
    if trade_id:
        metadata['trade_id'] = trade_id
    info = sanitized.get('info')
    if isinstance(info, str) and info:
        metadata['info'] = info[:128]
    event = FundingEvent(
        account_id=account_id,
        tran_id=tran_id,
        symbol=symbol,
        asset=asset,
        income_type=income_type,
        amount=amount,
        event_time=instant(time_ms),
        source='binance-rest-income',
        event_id=funding_event_id(income_type, tran_id),
        metadata=metadata,
    )
    return event, time_ms, sanitized


class FuturesAdapter:
    """Use a dedicated PaperStore for protocol state, separate from paper accounting.

    GET reads may be explicitly authorized. Submit/cancel never use real network.
    Restart/disconnect require full REST account/order reconciliation.
    """
    def __init__(self, client, store, *, account_id='offline', clock=lambda: datetime.now(timezone.utc),
                 recovery_config=None):
        if client.environment is not None:
            if account_id != client.environment.account_id:
                raise SafetyBlocked('explicit environment account identity required')
            account_id = (f'{client.environment.name}:{account_id}' if client.credentials is None
                          else credential_account_id(client.environment, client.credentials.key))
        self.client, self.store, self.account_id, self.clock = client, store, account_id, clock
        self.recovery_config = recovery_config if recovery_config is not None else OrderRecoveryConfig()
        self.get_confirmed_writes = False
        self.facts = None
        self.quantitative_observation = None
        self._read_v2_permission_early = False
        self._funding_synced = False
        self._last_funding_sync_ms = None
        self._funding_coverage_cache = None
        self.last_reconcile_summary = None
        self.last_audit_summary = None
        self.db = store.db
        self.db.execute('CREATE TABLE IF NOT EXISTS futures_orders (id TEXT PRIMARY KEY, payload TEXT NOT NULL, quote TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS futures_events (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS futures_rejections (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
        self.db.execute('''CREATE TABLE IF NOT EXISTS futures_receipts (
            id TEXT PRIMARY KEY, client_id TEXT NOT NULL, observed_at TEXT NOT NULL, payload TEXT NOT NULL
        )''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS futures_funding (
            id TEXT PRIMARY KEY, tran_id TEXT NOT NULL, event_time_ms INTEGER NOT NULL,
            payload TEXT NOT NULL, raw_payload TEXT NOT NULL, observed_at TEXT NOT NULL
        )''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS futures_income_coverage (
            scope TEXT PRIMARY KEY, covered_from_ms INTEGER NOT NULL, covered_through_ms INTEGER NOT NULL,
            complete INTEGER NOT NULL, updated_at TEXT NOT NULL, detail TEXT NOT NULL
        )''')
        self.db.execute('CREATE TABLE IF NOT EXISTS futures_interventions ('
                        'id TEXT PRIMARY KEY, event_time TEXT NOT NULL, payload TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS futures_force_order_coverage ('
                        'kind TEXT NOT NULL, symbol TEXT NOT NULL, start_ms INTEGER NOT NULL, '
                        'end_ms INTEGER NOT NULL, PRIMARY KEY(kind,symbol,start_ms,end_ms))')
        self.db.execute('CREATE TABLE IF NOT EXISTS futures_meta (id INTEGER PRIMARY KEY CHECK(id=1), account TEXT NOT NULL, reconciled INTEGER NOT NULL)')
        init_recovery_schema(self.db)
        with store.transaction():
            row = self.db.execute('SELECT account FROM futures_meta WHERE id=1').fetchone()
            if row is not None and row[0] != account_id:
                raise ValueError('persisted adapter account mismatch')
            self.db.execute('INSERT INTO futures_meta VALUES(1,?,0) ON CONFLICT(id) DO UPDATE SET reconciled=0', (account_id,))
            self._mark_non_terminal_unknown_in_tx()

    def _mark_non_terminal_unknown_in_tx(self):
        rows = self.db.execute('''SELECT o.id, o.payload, o.quote FROM futures_orders o
            LEFT JOIN futures_order_recovery r ON o.id = r.client_order_id
            WHERE r.client_order_id IS NULL OR r.archived = 0
               OR r.reconcile_required != 0
               OR r.confirmed_status NOT IN ('FILLED', 'CANCELED', 'REJECTED')''').fetchall()
        for key, raw, quote_raw in rows:
            record = decode(json.loads(raw))
            if record.snapshot.status not in TERMINAL:
                self._save(unknown(record), Decimal(quote_raw))

    @property
    def reconciled(self):
        return bool(self.db.execute('SELECT reconciled FROM futures_meta WHERE id=1').fetchone()[0])

    def _load(self, order_id):
        row = self.db.execute('SELECT payload,quote FROM futures_orders WHERE id=?', (order_id,)).fetchone()
        if row is None:
            raise KeyError(order_id)
        return decode(json.loads(row[0])), Decimal(row[1])

    def _save(self, record, quote):
        self.db.execute('INSERT INTO futures_orders VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,quote=excluded.quote',
                        (record.snapshot.intent.client_order_id, dumps(record), str(quote)))
        sync_order_recovery_on_save(self.db, record, quote)

    def order(self, order_id):
        return self._load(order_id)[0].snapshot

    def disconnect(self):
        with self.store.transaction():
            self.db.execute('UPDATE futures_meta SET reconciled=0')
            self._mark_non_terminal_unknown_in_tx()

    def _uncertain(self, order_id):
        with self.store.transaction():
            record, quote = self._load(order_id)
            self._save(unknown(record), quote)
            self.db.execute('UPDATE futures_meta SET reconciled=0')

    def submit_order(self, intent):
        from .network import DemoWriteRefused
        if not isinstance(self.client.transport, OfflineTransport):
            from .network import demo_network_permitted
            if not demo_network_permitted(self.client) or not self.client.transport._admission:
                raise SafetyBlocked('NO LIVE MONEY: submit requires offline or admitted Demo transport')
        params = order_parameters(intent)
        with self.store.transaction():
            row = self.db.execute('SELECT id FROM futures_orders WHERE id=?', (intent.client_order_id,)).fetchone()
            if row is not None:
                record, _ = self._load(intent.client_order_id)
                if record.snapshot.intent != intent:
                    raise ValueError('clientOrderId identity conflict')
                if record.snapshot.reconcile_required:
                    raise OutcomeUnknown('RECONCILE_REQUIRED: duplicate submission forbidden')
                # Query is safe; never POST the same client ID again.
                existing = True
            else:
                unresolved = any(
                    decode(json.loads(r[0])).snapshot.reconcile_required
                    for r in self.db.execute('''SELECT o.payload FROM futures_orders o
                        LEFT JOIN futures_order_recovery r ON o.id = r.client_order_id
                        WHERE r.client_order_id IS NULL OR r.archived = 0
                           OR r.reconcile_required != 0''')
                )
                if not self.reconciled or unresolved:
                    raise SafetyBlocked('RECONCILE_REQUIRED')
                if (self.store.max_orders is not None and
                        self.db.execute('SELECT count(*) FROM futures_orders').fetchone()[0] >= self.store.max_orders):
                    raise ValueError('adapter order capacity exhausted')
                # No confirmed exchange timestamp exists before dispatch.
                record = OrderRecord(OrderSnapshot(intent), instant(0), intent.limit_price or ZERO)
                self._save(unknown(record), ZERO)
                existing = False
        if existing:
            return self.query_order(intent.client_order_id)
        try:
            row = self.client.request('POST', '/fapi/v1/order', params)
        except (DemoWriteRefused, SafetyBlocked, TimeCalibrationError, AccountReadExpired):
            # Only this call's placeholder exists, and the transport never attempted HTTP.
            with self.store.transaction():
                self.db.execute('DELETE FROM futures_orders WHERE id=?', (intent.client_order_id,))
                self.db.execute('DELETE FROM futures_order_recovery WHERE client_order_id=?', (intent.client_order_id,))
            raise
        except ExchangeError as exc:
            if exc.category not in {'RATE_LIMIT', 'ORDER_NOT_FOUND'} and exc.status < 500:
                if self.get_confirmed_writes:
                    try:
                        return self.query_order(intent.client_order_id)
                    except ExchangeError as readback:
                        if readback.code != -2013 or readback.category != 'ORDER_NOT_FOUND':
                            self._uncertain(intent.client_order_id)
                            raise OutcomeUnknown('rejection requires GET confirmation') from None
                event = OrderEvent(intent.client_order_id, None, S.REJECTED, ZERO, None,
                                   self.clock(), 'binance-rest', 'reject:' + intent.client_order_id, ZERO)
                diagnostic = dict(client_order_id=intent.client_order_id, event_id=event.event_id,
                                  http_status=exc.status, code=exc.code, message=exc.message,
                                  category=exc.category)
                return self._apply(event, ZERO, rejection=diagnostic)
            self._uncertain(intent.client_order_id)
            raise OutcomeUnknown('order admission uncertain; reconcile') from None
        except (OutcomeUnknown, DataQualityError, ValueError, KeyError, TypeError):
            self._uncertain(intent.client_order_id)
            raise OutcomeUnknown('order response unconfirmed; reconcile without resubmitting') from None
        try:
            return self._confirm_write(row, intent.client_order_id)
        except (OutcomeUnknown, DataQualityError, ValueError, KeyError, TypeError):
            self._uncertain(intent.client_order_id)
            raise OutcomeUnknown('order response unconfirmed; reconcile without resubmitting') from None

    def cancel_order(self, client_order_id):
        from .network import DemoWriteRefused
        if not isinstance(self.client.transport, OfflineTransport):
            from .network import demo_network_permitted
            if not demo_network_permitted(self.client) or not self.client.transport._admission:
                raise SafetyBlocked('NO LIVE MONEY: cancel requires offline or admitted Demo transport')
        order = self.order(client_order_id)
        if order.reconcile_required:
            raise OutcomeUnknown('RECONCILE_REQUIRED')
        if order.status in TERMINAL:
            return self.query_order(client_order_id)
        try:
            row = self.client.request('DELETE', '/fapi/v1/order',
                                      dict(symbol=order.intent.instrument_id, origClientOrderId=client_order_id))
        except (DemoWriteRefused, SafetyBlocked, TimeCalibrationError, AccountReadExpired):
            raise
        except (OutcomeUnknown, DataQualityError, ValueError, KeyError, TypeError):
            self._uncertain(client_order_id)
            raise OutcomeUnknown('cancel unconfirmed; reconcile fills before releasing risk') from None
        try:
            return self._confirm_write(row, client_order_id)
        except (OutcomeUnknown, DataQualityError, ValueError, KeyError, TypeError):
            self._uncertain(client_order_id)
            raise OutcomeUnknown('cancel unconfirmed; reconcile fills before releasing risk') from None

    def _confirm_write(self, row, client_order_id):
        if self.get_confirmed_writes:
            try:
                return self.query_order(client_order_id)
            except ExchangeError:
                raise OutcomeUnknown('order readback unconfirmed; reconcile without resubmitting') from None
        # Binance write acknowledgments can omit cumulative quote. Query Order
        # supplies it for the journaled identity, including after a partial fill.
        if isinstance(row, dict) and 'cumQuote' not in row:
            try:
                return self.query_order(client_order_id)
            except ExchangeError:
                raise OutcomeUnknown('order readback unconfirmed; reconcile without resubmitting') from None
        return self._rest_order(row, client_order_id, source='WRITE_ACK')

    def _validate_network_identity(self):
        from .network import DemoNetworkTransport
        if (type(self.client.transport) is DemoNetworkTransport
                or isinstance(self.client.transport, ReadOnlyNetworkTransport) and self.client.environment is Environment.DEMO):
            credentials = self.client.credentials
            expected = (credential_account_id(Environment.DEMO, credentials.key)
                        if credentials is not None and credentials.environment is Environment.DEMO else None)
            if self.client.environment is not Environment.DEMO or self.account_id != expected:
                raise SafetyBlocked('Demo account identity changed; recovery blocked')

    def query_order(self, client_order_id, *, read=None):
        self._validate_network_identity()
        order = self.order(client_order_id)
        parameters = dict(symbol=order.intent.instrument_id)
        if order.exchange_order_id is None:
            parameters['origClientOrderId'] = client_order_id
        else:
            parameters['orderId'] = order.exchange_order_id
        try:
            row = self.client.request('GET', '/fapi/v1/order', parameters) if read is None else read()
            return self._rest_order(row, client_order_id)
        except (DataQualityError, ValueError, KeyError, TypeError):
            self._uncertain(client_order_id)
            raise

    def _rest_order(self, row, expected_id, *, source='GET'):
        record, previous_quote = self._load(expected_id)
        intent = record.snapshot.intent
        if (not isinstance(row, dict) or row['clientOrderId'] != expected_id or row['symbol'] != intent.instrument_id
                or row['side'] != intent.side.value or row['positionSide'] != 'BOTH'
                or row['type'] != intent.order_type.value or _decimal(row['origQty']) != intent.quantity):
            raise DataQualityError('order response identity mismatch')
        filled, quote = _decimal(row['executedQty']), _decimal(row['cumQuote'])
        delta, delta_quote = filled - record.snapshot.cumulative_filled_quantity, quote - previous_quote
        if delta < 0 or delta_quote < 0 or (delta == 0 and delta_quote != 0):
            raise DataQualityError('cumulative execution regression')
        fee = record.snapshot.cumulative_fee
        matching = []
        if filled:
            trades = self.user_trades(intent.instrument_id, order_id=row['orderId'])
            matching = [t for t in trades if str(t['orderId']) == str(row['orderId'])]
            if any(t['commissionAsset'] != 'USDT' for t in matching):
                raise DataQualityError('non-USDT commission cannot project shared cumulative fee')
            if sum((_decimal(t['qty']) for t in matching), ZERO) != filled:
                raise DataQualityError('incomplete account trades: fee UNKNOWN, reconcile required')
            if sum((_decimal(t['quoteQty']) for t in matching), ZERO) != quote:
                raise DataQualityError('trade notional does not match order cumulative quote')
            fee = sum((_decimal(t['commission']) for t in matching), ZERO)
        raw_status = row['status']
        if raw_status == 'PENDING_CANCEL':
            mapped_status = S.PARTIALLY_FILLED if filled > ZERO else S.SUBMITTED
        elif raw_status in STATUS:
            mapped_status = STATUS[raw_status]
        else:
            raise DataQualityError('unrecognized exchange order status')
        updated_at = instant(row['updateTime'])
        event = OrderEvent(expected_id, str(row['orderId']), mapped_status, filled,
                           delta_quote / delta if delta else None, updated_at,
                           'binance-rest', 'rest:' + hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest(), fee,
                           cumulative_filled_notional=quote,
                           execution_activities=tuple(OrderExecution(
                               f"{trade['symbol']}:{trade['id']}", _decimal(trade['qty']),
                               _decimal(trade['quoteQty']), instant(trade['time']))
                               for trade in matching))
        payload = json.dumps(dict(source=source, order=row, trades=matching), sort_keys=True)
        receipt_id = hashlib.sha256(payload.encode()).hexdigest()
        recovery_meta = dict(source=source, raw_status=raw_status, trades=matching, exchange_updated_at=updated_at)
        return self._apply(event, quote, receipt=(receipt_id, expected_id, self.clock().isoformat(), payload),
                           recovery_meta=recovery_meta)

    def _apply(self, event, quote, *, rejection=None, receipt=None, recovery_meta=None):
        with self.store.transaction():
            if receipt is not None:
                self.db.execute('''INSERT INTO futures_receipts VALUES (?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET observed_at=excluded.observed_at
                    WHERE futures_receipts.observed_at != excluded.observed_at''', receipt)
            if rejection is not None:
                self.db.execute('INSERT INTO futures_rejections VALUES(?,?)',
                                (event.client_order_id, json.dumps(rejection)))
            payload = dumps(event)
            duplicate = self.db.execute('SELECT payload FROM futures_events WHERE id=?', (event.event_id,)).fetchone()
            if duplicate is not None:
                # Same raw REST query maps to a zero delta on repetition. The
                # already stored event remains authoritative for idempotence.
                previous = decode(json.loads(duplicate[0]))
                if (previous.client_order_id, previous.status, previous.cumulative_filled_quantity, previous.cumulative_fee) != (
                    event.client_order_id, event.status, event.cumulative_filled_quantity, event.cumulative_fee):
                    raise DataQualityError('event identity conflict')
                record, _ = self._load(event.client_order_id)
                if (record.snapshot.reconcile_required and previous.status == record.confirmed_status
                        and previous.cumulative_filled_quantity == record.snapshot.cumulative_filled_quantity
                        and previous.cumulative_fee == record.snapshot.cumulative_fee):
                    record = advance(record, previous)
                    self._save(record, quote)
                sync_order_recovery_on_apply(
                    self.db, record, quote, now=self.clock(),
                    config=self.recovery_config, recovery_meta=recovery_meta,
                )
                return previous
            if (self.store.max_events is not None and
                    self.db.execute('SELECT count(*) FROM futures_events').fetchone()[0] >= self.store.max_events):
                raise ValueError('adapter event capacity exhausted')
            record, _ = self._load(event.client_order_id)
            if record.confirmed_status == S.NEW and event.status not in {S.SUBMITTED, S.REJECTED}:
                # A confirmed fill/cancel necessarily confirms acceptance first;
                # RESULT market responses can arrive already FILLED.
                accepted = replace(event, status=S.SUBMITTED, cumulative_filled_quantity=ZERO,
                                   cumulative_fee=ZERO, fill_price=None,
                                   cumulative_filled_notional=ZERO, execution_activities=())
                record = advance(record, accepted)
            updated = advance(record, event)
            self._save(updated, quote)
            self.db.execute('INSERT INTO futures_events VALUES(?,?)', (event.event_id, payload))
            sync_order_recovery_on_apply(
                self.db, updated, quote, now=self.clock(),
                config=self.recovery_config, recovery_meta=recovery_meta,
            )
        return event

    def open_orders(self, symbol=None):
        return self.client.request('GET', '/fapi/v1/openOrders', {} if symbol is None else {'symbol': symbol_name(symbol)})

    def all_orders(self, symbol, *, limit=100):
        return self.client.request('GET', '/fapi/v1/allOrders', {'symbol': symbol_name(symbol), 'limit': limit})

    def user_trades(self, symbol, *, order_id=None, from_id=None, start_time=None, end_time=None, limit=1000):
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError('userTrades limit must be in 1..1000')
        if from_id is not None and (start_time is not None or end_time is not None):
            raise ValueError('Binance userTrades forbids combining fromId with startTime/endTime')
        if order_id is not None and (from_id is not None or start_time is not None or end_time is not None):
            raise ValueError('Binance userTrades forbids combining orderId with fromId/startTime/endTime')
        if start_time is not None and end_time is not None:
            if end_time < start_time or end_time - start_time > MAX_QUERY_WINDOW_MS:
                raise ValueError('userTrades time window must be within 0..7 days')
        params = {'symbol': symbol_name(symbol), 'limit': limit}
        if order_id is not None:
            params['orderId'] = order_id
        if from_id is not None:
            params['fromId'] = from_id
        if start_time is not None:
            params['startTime'] = start_time
        if end_time is not None:
            params['endTime'] = end_time
        rows = self.client.request('GET', '/fapi/v1/userTrades', params)
        if not isinstance(rows, list) or len(rows) >= limit:
            raise DataQualityError('trade history incomplete; explicit pagination required')
        keys = [(t['symbol'], t['id']) for t in rows]
        if len(keys) != len(set(keys)):
            raise DataQualityError('duplicate actual trades')
        return tuple(rows)

    def user_trades_paginated(self, symbol, *, from_id=None, start_time=None, end_time=None,
                              limit=None, max_pages=None):
        rows, _ = fetch_user_trades_paginated(
            self, symbol, from_id=from_id, start_time=start_time, end_time=end_time,
            limit=self.recovery_config.trade_page_limit if limit is None else limit,
            max_pages=self.recovery_config.trade_max_pages if max_pages is None else max_pages,
        )
        return rows

    def income(self, symbol=None, *, start_time=None, end_time=None, income_type=None, limit=INCOME_PAGE_LIMIT):
        """Raw single-page /fapi/v1/income read; unwindowed reads never prove history coverage."""
        if type(limit) is not int or not 1 <= limit <= INCOME_PAGE_LIMIT:
            raise DataQualityError('invalid income page limit')
        params = {'limit': limit}
        if symbol is not None:
            params['symbol'] = symbol_name(symbol)
        if income_type is not None:
            if not isinstance(income_type, str) or not income_type.strip():
                raise DataQualityError('invalid incomeType filter')
            params['incomeType'] = income_type
        if start_time is not None:
            params['startTime'] = _to_ms(start_time)
        if end_time is not None:
            params['endTime'] = _to_ms(end_time)
        rows = self.client.request('GET', '/fapi/v1/income', params)
        if not isinstance(rows, list) or len(rows) > limit:
            raise DataQualityError('income window incomplete; explicit pagination required')
        if start_time is None and end_time is None and len(rows) >= limit:
            raise DataQualityError('income window incomplete; explicit pagination required')
        return tuple(rows)

    def income_window(self, *, start_time, end_time, symbol=None, income_type=None,
                      limit=INCOME_PAGE_LIMIT, max_window_ms=INCOME_MAX_WINDOW_MS,
                      max_pages=INCOME_MAX_PAGES):
        """Read a bounded, chunked, paginated /fapi/v1/income interval with explicit coverage checks."""
        self._validate_network_identity()
        if start_time is None or end_time is None:
            raise DataQualityError('explicit start_time and end_time required for income coverage')
        start_ms, end_ms = _to_ms(start_time), _to_ms(end_time)
        if start_ms > end_ms:
            raise DataQualityError('income start_time exceeds end_time')
        if type(limit) is not int or not 1 <= limit <= INCOME_PAGE_LIMIT:
            raise DataQualityError('invalid income page limit')
        if type(max_window_ms) is not int or max_window_ms < 1:
            raise DataQualityError('invalid income max_window_ms')
        if type(max_pages) is not int or max_pages < 1:
            raise DataQualityError('invalid income max_pages')
        expected_symbol = None if symbol is None else symbol_name(symbol)
        if income_type is not None and (not isinstance(income_type, str) or not income_type.strip()):
            raise DataQualityError('invalid incomeType filter')

        chunks = []
        cursor = start_ms
        while cursor <= end_ms:
            chunk_end = min(end_ms, cursor + max_window_ms - 1)
            chunks.append((cursor, chunk_end))
            if len(chunks) > INCOME_MAX_WINDOWS:
                raise DataQualityError('income history span exceeds bounded window budget')
            cursor = chunk_end + 1

        collected = []
        funding_ids = set()
        pages = 0
        for chunk_start, chunk_end in chunks:
            rows, page_count = fetch_income_paginated(
                self, symbol=expected_symbol, income_type=income_type,
                start_time=chunk_start, end_time=chunk_end, limit=limit, max_pages=max_pages,
            )
            for row in rows:
                if row['incomeType'] == 'FUNDING_FEE':
                    tran_id = canonical_tran_id(row['tranId'])
                    if tran_id in funding_ids:
                        raise DataQualityError(f'funding event identity conflict for tranId={tran_id}')
                    funding_ids.add(tran_id)
            self._record_intervention_income(rows)
            collected.extend(rows)
            pages += page_count

        return IncomeWindowResult(
            start_ms=start_ms,
            end_ms=end_ms,
            rows=tuple(collected),
            windows=len(chunks),
            pages=pages,
            symbol=expected_symbol,
            income_type=income_type,
            complete=True,
        )

    def risk_account(self, account):
        """Attach covered official wallet transfers, not strategy allocations."""
        from factorlab.trading.cash_flow import cash_flow_checkpoint
        from .recovery import EXCHANGE_HISTORY_RETENTION_SECONDS

        end_ms = _to_ms(account.observed_at)
        row = self.db.execute("SELECT detail FROM futures_income_coverage WHERE scope='CAPITAL_TRANSFER'").fetchone()
        previous = None if row is None else decode(json.loads(row[0]))
        overlap = timedelta(milliseconds=INCOME_OVERLAP_MS)
        start = (account.observed_at if previous is None else previous['through']) - overlap
        if previous is not None and (account.observed_at < previous['through'] or
                account.observed_at - start > timedelta(seconds=EXCHANGE_HISTORY_RETENTION_SECONDS)):
            return replace(account, cumulative_external_cash_flow=None)
        try:
            window = self.income_window(start_time=start, end_time=end_ms)
        except (ExchangeError, OutcomeUnknown):
            return replace(account, cumulative_external_cash_flow=None)
        if not window.complete:
            return replace(account, cumulative_external_cash_flow=None)
        records = []
        for entry in window.rows:
            time_ms, kind, amount, asset, _, tran_id, _, _ = validate_income_row(entry)
            if kind == 'TRANSFER' and asset == 'USDT':
                records.append((kind + ':' + tran_id, instant(time_ms), amount))
            elif kind not in {'REALIZED_PNL', 'FUNDING_FEE', 'COMMISSION', 'INSURANCE_CLEAR',
                              'WELCOME_BONUS', 'COMMISSION_REBATE', 'API_REBATE',
                              'REFERRAL_KICKBACK', 'CONTEST_REWARD', 'DELIVERED_SETTELMENT',
                              'DELISTING_SETTLEMENT', 'FEE_RETURN', 'AUTO_EXCHANGE'}:
                return replace(account, cumulative_external_cash_flow=None)
        # Exchange timestamps have millisecond precision.
        end = instant(end_ms)
        start = instant(_to_ms(start))
        state = cash_flow_checkpoint(previous, records, start=start, end=end, retain_from=end - overlap)
        context = nullcontext() if self.db.in_transaction else self.store.transaction()
        with context:
            self.db.execute('INSERT INTO futures_income_coverage VALUES(?,?,?,?,?,?) '
                'ON CONFLICT(scope) DO UPDATE SET covered_from_ms=excluded.covered_from_ms, '
                'covered_through_ms=excluded.covered_through_ms, complete=excluded.complete, '
                'updated_at=excluded.updated_at, detail=excluded.detail',
                ('CAPITAL_TRANSFER', _to_ms(state['origin']), end_ms, 1, end.isoformat(), dumps(state)))
        return replace(account, cumulative_external_cash_flow=state['total'])

    def _record_intervention_income(self, rows):
        from dataclasses import asdict
        from .intervention import insurance_clear_fact
        context = nullcontext() if self.db.in_transaction else self.store.transaction()
        with context:
            for row in rows:
                if row['incomeType'] != 'INSURANCE_CLEAR':
                    continue
                fact = insurance_clear_fact(self.account_id, row)
                payload = dumps(asdict(fact))
                saved = self.db.execute('SELECT payload FROM futures_interventions WHERE id=?',
                                        (fact.event_id,)).fetchone()
                if saved is not None:
                    if saved[0] != payload:
                        raise DataQualityError('exchange intervention identity conflict')
                    continue
                self.db.execute('INSERT INTO futures_interventions VALUES(?,?,?)',
                                (fact.event_id, fact.event_time.isoformat(), payload))

    def force_orders_window(self, *, start_time, end_time, symbol=None, max_requests=256,
                            refresh=False):
        """Acquire order snapshots; refresh=True re-reads covered creation-time intervals.

        Historical coverage does not guarantee synchronization of later order revisions.
        """
        from .force_orders import collect_force_orders
        return collect_force_orders(self, start_ms=_to_ms(start_time), end_ms=_to_ms(end_time),
                                    symbol=symbol, max_requests=max_requests, refresh=refresh)

    def force_orders_coverage(self, *, symbol=None):
        """Return durable inclusive acquisition intervals, independently by query category.

        None selects account-wide queries; symbol-specific coverage is not interchangeable.
        """
        scope = '' if symbol is None else symbol_name(symbol)
        rows = self.db.execute('SELECT kind,start_ms,end_ms FROM futures_force_order_coverage '
                               'WHERE symbol=? ORDER BY kind,start_ms,end_ms', (scope,))
        return tuple(dict(kind=kind, symbol=symbol, start_ms=start, end_ms=end, complete=True)
                     for kind, start, end in rows)

    def exchange_intervention_facts(self):
        """Return acquired exchange evidence, not inferred liquidation or synthetic fills."""
        from .intervention import ExchangeInterventionFact
        rows = self.db.execute('SELECT payload FROM futures_interventions ORDER BY event_time,id')
        facts = []
        for raw, in rows:
            values = decode(json.loads(raw))
            values['evidence'] = tuple(tuple(pair) for pair in values['evidence'])
            facts.append(ExchangeInterventionFact(**values))
        return tuple(facts)

    def funding_events(self):
        """Return persisted confirmed funding events ordered by exchange time and tranId."""
        rows = self.db.execute(
            'SELECT payload FROM futures_funding ORDER BY event_time_ms, tran_id'
        ).fetchall()
        return tuple(decode(json.loads(raw)) for (raw,) in rows)

    def _confirmed_funding_usdt(self, observed_at):
        return sum(
            (event.amount for event in self.funding_events()
             if event.asset == 'USDT' and event.event_time <= observed_at),
            ZERO,
        )

    def funding_coverage(self, scope='FUNDING_FEE'):
        row = self.db.execute(
            'SELECT covered_from_ms, covered_through_ms, complete, updated_at, detail '
            'FROM futures_income_coverage WHERE scope=?',
            (scope,),
        ).fetchone()
        if row is None:
            self._funding_coverage_cache = None
            return None
        persisted = dict(
            scope=scope,
            covered_from_ms=row[0],
            covered_through_ms=row[1],
            complete=bool(row[2]),
            updated_at=row[3],
            detail=json.loads(row[4]),
        )
        cache = self._funding_coverage_cache
        if (cache is not None and cache.get('scope') == scope and persisted['complete']
                and cache['covered_from_ms'] == persisted['covered_from_ms']
                and cache['covered_through_ms'] >= persisted['covered_through_ms']):
            return dict(cache)
        return persisted

    def _earliest_activity_ms(self):
        # Read the time fields directly from SQLite instead of rebuilding each
        # archived order, receipt and event on every funding poll.
        earliest, = self.db.execute('''
            SELECT MIN(ms) FROM (
                SELECT CAST(ROUND(unixepoch(payload ->> '$.fields.event_time.utc', 'subsec') * 1000)
                            AS INTEGER) AS ms
                FROM futures_events WHERE payload ->> '$.type' = 'OrderEvent'
                UNION ALL
                SELECT CAST(ROUND(unixepoch(payload ->> '$.fields.observed_at.utc', 'subsec') * 1000)
                            AS INTEGER)
                FROM futures_orders
                UNION ALL
                SELECT payload ->> '$.order.time' FROM futures_receipts
                WHERE json_type(payload, '$.order.time') = 'integer'
                UNION ALL
                SELECT payload ->> '$.order.updateTime' FROM futures_receipts
                WHERE json_type(payload, '$.order.updateTime') = 'integer'
                UNION ALL
                SELECT trade.value ->> '$.time'
                FROM futures_receipts, json_each(futures_receipts.payload, '$.trades') AS trade
                WHERE json_type(trade.value, '$.time') = 'integer'
                UNION ALL
                SELECT event_time_ms FROM futures_funding
            ) WHERE ms > 0
        ''').fetchone()
        return earliest

    def sync_funding(self, *, start_time=None, end_time=None, overlap_ms=INCOME_OVERLAP_MS,
                     page_limit=INCOME_PAGE_LIMIT, max_window_ms=INCOME_MAX_WINDOW_MS,
                     max_pages=INCOME_MAX_PAGES):
        """Read, validate, and durably persist confirmed FUNDING_FEE settlements via GET only."""
        try:
            return self._sync_funding(
                start_time=start_time,
                end_time=end_time,
                overlap_ms=overlap_ms,
                page_limit=page_limit,
                max_window_ms=max_window_ms,
                max_pages=max_pages,
            )
        except (DataQualityError, ValueError, KeyError, TypeError, SafetyBlocked):
            self._funding_synced = False
            self._last_funding_sync_ms = None
            self._funding_coverage_cache = None
            self.disconnect()
            raise

    def _sync_funding(self, *, start_time, end_time, overlap_ms, page_limit, max_window_ms, max_pages):
        self._validate_network_identity()
        if type(overlap_ms) is not int or overlap_ms < 0:
            raise DataQualityError('invalid income overlap_ms')
        end_ms = _to_ms(self.clock()) if end_time is None else _to_ms(end_time)
        explicit_start_ms = None if start_time is None else _to_ms(start_time)
        if explicit_start_ms is not None and explicit_start_ms > end_ms:
            raise DataQualityError('funding sync start_time exceeds end_time')
        earliest_ms = self._earliest_activity_ms()
        coverage = self.funding_coverage()

        candidates = [value for value in (explicit_start_ms, earliest_ms) if value is not None]
        if coverage is not None and coverage['complete']:
            candidates.append(coverage['covered_from_ms'])
            target_origin_ms = min(candidates)
        else:
            target_origin_ms = min(candidates) if candidates else max(0, end_ms - max_window_ms)
        if target_origin_ms > end_ms:
            target_origin_ms = end_ms

        ranges = []
        if coverage is None or not coverage['complete']:
            ranges.append((target_origin_ms, end_ms))
            new_from_ms, new_through_ms = target_origin_ms, end_ms
        else:
            cov_from, cov_through = coverage['covered_from_ms'], coverage['covered_through_ms']
            inc_end = max(end_ms, cov_through)
            inc_start = max(target_origin_ms, cov_through - overlap_ms)
            if inc_start > inc_end:
                inc_start = inc_end
            if target_origin_ms < cov_from:
                if inc_start <= cov_from:
                    ranges.append((target_origin_ms, inc_end))
                else:
                    ranges.append((target_origin_ms, cov_from))
                    ranges.append((inc_start, inc_end))
            else:
                ranges.append((inc_start, inc_end))
            new_from_ms = min(target_origin_ms, cov_from)
            new_through_ms = max(end_ms, cov_through)

        parsed_by_id = {}
        total_windows = 0
        total_pages = 0
        for r_start, r_end in ranges:
            window = self.income_window(
                start_time=r_start,
                end_time=r_end,
                symbol=None,
                income_type='FUNDING_FEE',
                limit=page_limit,
                max_window_ms=max_window_ms,
                max_pages=max_pages,
            )
            total_windows += window.windows
            total_pages += window.pages
            for row in window.rows:
                event, time_ms, sanitized = _funding_event_from_row(self.account_id, row)
                existing = parsed_by_id.get(event.event_id)
                if existing is not None:
                    if funding_identity_key(existing[0]) != funding_identity_key(event):
                        raise DataQualityError(f'funding event identity conflict for tranId={event.tran_id}')
                    continue
                parsed_by_id[event.event_id] = (event, time_ms, sanitized)

        ordered = sorted(parsed_by_id.values(), key=lambda item: (item[1], item[0].tran_id))
        observed_at = self.clock().isoformat()
        existing_rows = {
            row_id: decode(json.loads(raw))
            for row_id, raw in self.db.execute('SELECT id, payload FROM futures_funding').fetchall()
        }
        newly_recorded = []
        to_insert = []
        for event, time_ms, sanitized in ordered:
            previous = existing_rows.get(event.event_id)
            if previous is not None:
                if (not isinstance(previous, FundingEvent)
                        or funding_identity_key(previous) != funding_identity_key(event)):
                    raise DataQualityError(f'funding event identity conflict for tranId={event.tran_id}')
                continue
            to_insert.append((event, time_ms, sanitized))
            newly_recorded.append(event)

        detail = dict(
            ranges=[[r_start, r_end] for r_start, r_end in ranges],
            windows=total_windows,
            pages=total_pages,
            events_seen=len(ordered),
            newly_recorded=len(newly_recorded),
            overlap_ms=overlap_ms,
            max_window_ms=max_window_ms,
        )
        need_db_write = (
            bool(to_insert)
            or coverage is None
            or not coverage['complete']
            or new_from_ms < coverage['covered_from_ms']
            or new_through_ms > coverage['covered_through_ms']
        )
        if need_db_write:
            with self.store.transaction():
                for event, time_ms, sanitized in to_insert:
                    if (self.store.max_events is not None
                            and self.db.execute('SELECT count(*) FROM futures_funding').fetchone()[0] >= self.store.max_events):
                        raise ValueError('adapter funding event capacity exhausted')
                    self.db.execute(
                        'INSERT INTO futures_funding VALUES(?,?,?,?,?,?)',
                        (event.event_id, event.tran_id, time_ms, dumps(event),
                         json.dumps(sanitized, sort_keys=True), observed_at),
                    )
                self.db.execute(
                    '''INSERT INTO futures_income_coverage VALUES(?,?,?,?,?,?)
                       ON CONFLICT(scope) DO UPDATE SET
                       covered_from_ms=excluded.covered_from_ms,
                       covered_through_ms=excluded.covered_through_ms,
                       complete=excluded.complete,
                       updated_at=excluded.updated_at,
                       detail=excluded.detail''',
                    ('FUNDING_FEE', new_from_ms, new_through_ms, 1, observed_at, json.dumps(detail, sort_keys=True)),
                )
        self._funding_coverage_cache = dict(
            scope='FUNDING_FEE',
            covered_from_ms=new_from_ms,
            covered_through_ms=new_through_ms,
            complete=True,
            updated_at=observed_at,
            detail=detail,
        )
        self._funding_synced = True
        self._last_funding_sync_ms = end_ms

        return FundingSyncResult(
            start_ms=ranges[0][0],
            end_ms=ranges[-1][1],
            covered_from_ms=new_from_ms,
            covered_through_ms=new_through_ms,
            events=self.funding_events(),
            newly_recorded=tuple(newly_recorded),
            windows=total_windows,
            pages=total_pages,
            complete=True,
        )

    def classify_orders(self):
        return classify_orders(self.db)

    def order_consistency_index(self):
        return order_consistency_rows(self.db)

    def recovery_status(self):
        result = recovery_status(self.db)
        coverage = self.funding_coverage()
        if coverage is not None:
            result['watermarks']['income:*:FUNDING_FEE'] = coverage
        return result

    def audit_due(self):
        return audit_due(self.db, now=self.clock(), config=self.recovery_config)[0]

    def audit_history(self, *, symbols=None, audit_batch_size=None, include_income=False,
                      force=False, reason='EXPLICIT', expand_full_trades=False):
        return audit_history(
            self, symbols=symbols, audit_batch_size=audit_batch_size,
            include_income=include_income, force=force, reason=reason,
            expand_full_trades=expand_full_trades,
        )

    def audit_if_due(self, *, include_income=False):
        due, reason, _ = audit_due(self.db, now=self.clock(), config=self.recovery_config)
        if not due:
            return None
        return self.audit_history(
            include_income=include_income, reason=reason,
        )

    def read_activity(self, symbol):
        facts = self.read_facts()
        return replace(facts, trades=self.user_trades(symbol), income=self.income(symbol))

    def read_facts(self, *, sync_funding=False):
        try:
            return self._read_facts(sync_funding=sync_funding)
        except (DataQualityError, ValueError, KeyError, TypeError, SafetyBlocked):
            self.facts = None
            self.disconnect()
            raise

    def _read_facts(self, *, sync_funding):
        from .network import DemoNetworkTransport
        parallel = type(self.client.transport) is DemoNetworkTransport
        self._validate_network_identity()
        if parallel:
            self.quantitative_observation = None
            self.client.demo_time(min_valid_seconds=ACCOUNT_READ_SECONDS)
        started = self.client.monotonic()
        observed_at = self.clock()
        error = None
        read_windows = {}
        try:
            with self._account_reads(observed_at, started, read_windows,
                                     parallel=parallel, sync_funding=sync_funding) as read:
                facts = self._assemble_facts(observed_at, started, read)
            if parallel:
                facts = replace(facts, read_windows=read_windows)
                facts.confirmed_position_amounts()
                facts.open_order_identities()
                self._require_fresh_account_read(observed_at, started, self.clock())
        except Exception as exc:
            error = getattr(exc, 'category', type(exc).__name__)
            if parallel and self.quantitative_observation is None:
                from .quantitative import QuantitativeObservation
                self.quantitative_observation = QuantitativeObservation(error=error)
            raise
        finally:
            if parallel:
                self.client._clock_event('account_read_set', started_at=observed_at.isoformat(),
                    started_monotonic=started, ended_at=self.clock().isoformat(),
                    ended_monotonic=self.client.monotonic(), error=error)
        self.facts = facts
        return facts

    @contextmanager
    def _account_reads(self, observed_at, started, read_windows, *, parallel, sync_funding):
        if not parallel:
            def read(path):
                payload = self.client.request('GET', path)
                self._require_fresh_account_read(observed_at, started, self.clock())
                return payload
            yield read
            if sync_funding:
                self.sync_funding(end_time=observed_at)
            return

        window = AccountReadWindow(started + ACCOUNT_READ_SECONDS)
        early_permission = self._read_v2_permission_early

        def fetch(path):
            reader = self.client.account_reader(window)
            stage = _RECOVERY_READS.get(path)
            before = None if stage is None else reader.demo_time(allow_refresh=False)
            payload = reader.request('GET', path)
            bounds = None
            if before is not None:
                after = reader.demo_time(allow_refresh=False)
                bounds = (floor(before.lower_ms), ceil(after.upper_ms))
            permission = None
            if path == ACCOUNT_PATH:
                if not early_permission and isinstance(payload, dict) and 'canTrade' not in payload:
                    permission = reader.request('GET', ACCOUNT_PERMISSION_PATH)
            return payload, permission, bounds

        endpoints = (*ACCOUNT_PATHS, QUANTITATIVE_PATH)
        if early_permission:
            endpoints = (ACCOUNT_PERMISSION_PATH, *endpoints)
        with ThreadPoolExecutor(max_workers=6, thread_name_prefix='demo-account') as pool:
            pending = {path: pool.submit(fetch, path) for path in endpoints}
            if sync_funding:
                # Funding uses the same cutoff as the account read set. Keep its SQLite work
                # on the owner thread while the account workers wait for network responses.
                self.sync_funding(end_time=observed_at)
            _, unfinished = wait(pending.values(), timeout=max(0, window.deadline - self.client.monotonic()))
            if unfinished:
                for future in unfinished:
                    future.cancel()
                raise AccountReadExpired('STALE_ACCOUNT: account read set exceeded five seconds')

            def read(path):
                if path == ACCOUNT_PERMISSION_PATH and not early_permission:
                    return pending[ACCOUNT_PATH].result()[1]
                payload, _, bounds = pending[path].result()
                if bounds is not None:
                    read_windows[_RECOVERY_READS[path]] = bounds
                return payload

            yield read

    def _assemble_facts(self, observed_at, started, read):
        account, risk, mode, orders, config = (read(path) for path in ACCOUNT_PATHS)
        if not isinstance(account, dict) or not isinstance(mode, dict) or not all(
                isinstance(rows, list) and all(isinstance(row, dict) for row in rows)
                for rows in (risk, orders, config)):
            raise DataQualityError('invalid account response shapes')
        hedge = mode.get('dualSidePosition')
        if hedge is not None and type(hedge) is not bool:
            raise DataQualityError('invalid position mode')
        from .quantitative import account_can_trade, observe_quantitative
        quantitative = None
        can_trade = account_can_trade(account)
        from .network import DemoNetworkTransport
        readonly_demo = (isinstance(self.client.transport, ReadOnlyNetworkTransport)
                         and self.client.environment is Environment.DEMO)
        network_demo = type(self.client.transport) is DemoNetworkTransport
        if network_demo or readonly_demo:
            permission_missing = 'canTrade' not in account
            if network_demo and permission_missing:
                # Remember the response shape. Each round still reads a new permission.
                self._read_v2_permission_early = True
            if permission_missing or (network_demo and self._read_v2_permission_early):
                try:
                    can_trade = account_can_trade(account, read(ACCOUNT_PERMISSION_PATH))
                except DataQualityError:
                    if not readonly_demo:
                        raise
                if network_demo and not permission_missing:
                    if can_trade is None:
                        raise DataQualityError('conflicting Demo account trade permissions')
                    self._read_v2_permission_early = False
            from .quantitative import QuantitativeObservation
            try:
                status = read(QUANTITATIVE_PATH)
            except (DataQualityError, OSError, TimeoutError) as error:
                category = error.category if isinstance(error, ExchangeError) else type(error).__name__
                quantitative = QuantitativeObservation(error=category)
                if not readonly_demo:
                    self.quantitative_observation = quantitative
                    raise
            else:
                quantitative = observe_quantitative(status)
            self.quantitative_observation = quantitative
            if quantitative.error and not readonly_demo:
                self.facts = None
                raise DataQualityError('quantitative observation UNKNOWN: ' + quantitative.error)
        assets, positions = account.get('assets'), account.get('positions')
        assets_known = isinstance(assets, list) and all(isinstance(row, dict) for row in assets)
        positions_known = isinstance(positions, list) and all(isinstance(row, dict) for row in positions)
        self._require_fresh_account_read(observed_at, started, self.clock())
        return AccountFacts(self.account_id, observed_at, tuple(assets) if assets_known else (),
            tuple(positions) if positions_known else (), tuple(risk), tuple(orders), (), (), hedge, tuple(config),
            assets_known and positions_known, can_trade, quantitative, read_started_monotonic=started)

    def _require_fresh_account_read(self, observed_at, started, now):
        if (self.client.environment is Environment.DEMO
                and (self.client.monotonic() - started > ACCOUNT_READ_SECONDS
                     or not 0 <= (now - observed_at).total_seconds() <= ACCOUNT_READ_SECONDS)):
            raise AccountReadExpired('STALE_ACCOUNT: account read set exceeded five seconds')

    def read_account(self):
        return self._account_snapshot(self.read_facts())

    def _open_order_snapshots(self):
        rows = self.db.execute('''SELECT o.payload FROM futures_orders o
            LEFT JOIN futures_order_recovery r ON o.id = r.client_order_id
            WHERE r.client_order_id IS NULL OR r.archived = 0
               OR r.reconcile_required != 0
               OR r.confirmed_status NOT IN ('FILLED', 'CANCELED', 'REJECTED')''').fetchall()
        return [snap for (raw,) in rows if (snap := decode(json.loads(raw)).snapshot).status not in TERMINAL]

    def _account_snapshot(self, facts):
        open_orders = self._open_order_snapshots()
        known = {o.intent.client_order_id for o in open_orders}
        actual = {o['clientOrderId'] for o in facts.open_orders}
        return facts.shared(open_orders, reconciled=self.reconciled and known == actual)

    def reconcile(self, *, full_history=False):
        return self._reconcile(full_history=full_history)

    def _reconcile(self, *, initial_facts=None, full_history=False, sync_funding=False):
        # Any failure leaves the durable global risk gate closed.
        self.disconnect()
        if initial_facts is not None:
            self._validate_network_identity()
            has_orders = self.db.execute('SELECT 1 FROM futures_orders LIMIT 1').fetchone() is not None
            if has_orders or initial_facts is not self.facts:
                raise SafetyBlocked('initial Demo facts require an unchanged empty order journal')
            facts = initial_facts
            snapshot = facts.shared(reconciled=not facts.open_orders)
            if not snapshot.reconciled:
                raise DataQualityError('account incomplete, hedge mode or unmanaged open orders: reconciliation blocked')
            self._require_fresh_account_read(facts.observed_at, facts.read_started_monotonic, self.clock())
            now_iso = self.clock().isoformat()
            with self.store.transaction():
                self.db.execute('UPDATE futures_meta SET reconciled=1')
                base = account_baseline(facts)
                if base is not None:
                    base['funding_usdt'] = str(self._confirmed_funding_usdt(facts.observed_at))
                    save_state(self.db, 'account_baseline', base, now_iso)
                gstate = ensure_global_state(self.db, now_iso)
                gstate.update(
                    has_unknown=False, unknown_count=0, active_count=0, incomplete_count=0,
                    archived_count=0, realtime_rounds=int(gstate.get('realtime_rounds', 0)) + 1,
                    last_realtime_reconcile_at=now_iso,
                )
                save_state(self.db, 'global', gstate, now_iso)
            self.last_reconcile_summary = dict(
                mode='INITIAL_EMPTY', unknown_queried=0, active_queried=0,
                incomplete_queried=0, archived_skipped=0, archived_queried=0,
                reactive_audit_triggered=False, reopened_archived=0,
            )
            return self._account_snapshot(facts)

        # Tier-1 real-time trading admission recovery: check latched historical conflicts first.
        global_state = load_state(self.db, 'global')
        if global_state and global_state.get('history_audit_status') in {'CONFLICT', 'DEGRADED_GAP'} and not full_history:
            self.audit_history(force=True, reason='RESOLVE_LATCHED_CONFLICT')

        buckets = classify_orders(self.db)
        to_query = list(buckets['unknown']) + list(buckets['active']) + list(buckets['economic_incomplete'])
        archived_queried = 0
        if full_history:
            to_query.extend(buckets['archived_exchange'])
            archived_queried = len(buckets['archived_exchange'])

        pre_tier1 = {}
        for key in to_query:
            snap = self.order(key)
            pre_tier1[key] = (snap.intent.instrument_id, snap.intent.side,
                              snap.cumulative_filled_quantity, snap.cumulative_fee)

        for key in to_query:
            self.query_order(key)

        expected_pos_deltas = {}
        tier1_economic_changed = False
        for key, (sym, side, before_filled, before_fee) in pre_tier1.items():
            snap = self.order(key)
            fill_delta = snap.cumulative_filled_quantity - before_filled
            fee_delta = snap.cumulative_fee - before_fee
            if fill_delta != ZERO or fee_delta != ZERO:
                tier1_economic_changed = True
            if fill_delta != ZERO:
                signed = fill_delta if side is Side.BUY else -fill_delta
                expected_pos_deltas[sym] = expected_pos_deltas.get(sym, ZERO) + signed
                if expected_pos_deltas[sym] == ZERO:
                    del expected_pos_deltas[sym]

        sync_funding = sync_funding and self.db.execute('SELECT 1 FROM futures_orders LIMIT 1').fetchone() is not None
        facts = self.read_facts(sync_funding=sync_funding)
        actual = {o['clientOrderId'] for o in facts.open_orders}

        # Live openOrders cross-check: never let an archived order remain open on exchange.
        reopened = [cid for cid in buckets['archived'] if cid in actual]
        if reopened:
            for cid in reopened:
                with self.store.transaction():
                    mark_order_unarchived(self.db, cid, 'OPEN_ON_EXCHANGE')
                self.query_order(cid)
            facts = self.read_facts(sync_funding=sync_funding)
            actual = {o['clientOrderId'] for o in facts.open_orders}
        funding_total = self._confirmed_funding_usdt(facts.observed_at)

        # Reactive late-fill / fee-drift check when archived exchange orders exist and account baseline shifted.
        reactive_audit_triggered = False
        current_baseline = account_baseline(facts)
        if buckets['archived_exchange'] and not full_history and current_baseline is not None:
            previous_baseline = load_state(self.db, 'account_baseline')
            if previous_baseline is not None and current_baseline != previous_baseline:
                pos_deltas, wallet_delta = baseline_deltas(previous_baseline, current_baseline)
                funding_delta = funding_total - Decimal(previous_baseline.get('funding_usdt', '0'))
                unexplained_wallet = (wallet_delta != ZERO and wallet_delta != funding_delta
                                      and not tier1_economic_changed)
                if pos_deltas != expected_pos_deltas or unexplained_wallet:
                    reactive_audit_triggered = True
                    audit = self.audit_history(
                        force=True, reason='ACCOUNT_BASELINE_DELTA', audit_batch_size=0,
                    )
                    if not audit['late_discoveries'] and not audit['expanded_scan']:
                        # Expand trade scan across retained history if narrow overlap did not explain delta.
                        self.audit_history(
                            force=True, reason='ACCOUNT_BASELINE_EXPANDED',
                            audit_batch_size=0, expand_full_trades=True,
                        )
                    facts = self.read_facts()
                    actual = {o['clientOrderId'] for o in facts.open_orders}
                    current_baseline = account_baseline(facts)

        open_orders = self._open_order_snapshots()
        known = {o.intent.client_order_id for o in open_orders}
        snapshot = facts.shared(reconciled=known == actual)
        if not snapshot.reconciled:
            raise DataQualityError('account incomplete, hedge mode or unmanaged open orders: reconciliation blocked')

        final_buckets = classify_orders(self.db)
        if final_buckets['unknown']:
            raise DataQualityError('unresolved UNKNOWN orders remain; reconciliation blocked')

        now_iso = self.clock().isoformat()
        with self.store.transaction():
            gstate = ensure_global_state(self.db, now_iso)
            if gstate.get('history_audit_status') in {'CONFLICT', 'DEGRADED_GAP'}:
                raise DataQualityError('historical audit conflict/gap unresolved; reconciliation blocked')
            self.db.execute('UPDATE futures_meta SET reconciled=1')
            if current_baseline is not None:
                current_baseline['funding_usdt'] = str(funding_total)
                save_state(self.db, 'account_baseline', current_baseline, now_iso)
            gstate.update(
                has_unknown=False,
                unknown_count=0,
                active_count=len(final_buckets['active']),
                incomplete_count=len(final_buckets['economic_incomplete']),
                archived_count=len(final_buckets['archived']),
                realtime_rounds=int(gstate.get('realtime_rounds', 0)) + 1,
                rounds_since_audit=(0 if reactive_audit_triggered
                                    else int(gstate.get('rounds_since_audit', 0)) + 1),
                last_realtime_reconcile_at=now_iso,
            )
            save_state(self.db, 'global', gstate, now_iso)

        self.last_reconcile_summary = dict(
            mode='FULL_HISTORY' if full_history else 'INCREMENTAL_REALTIME',
            unknown_queried=len(buckets['unknown']),
            active_queried=len(buckets['active']),
            incomplete_queried=len(buckets['economic_incomplete']),
            archived_skipped=0 if full_history else len(buckets['archived_exchange']),
            archived_queried=archived_queried,
            local_rejected_skipped=len(buckets['local_rejected']),
            reactive_audit_triggered=reactive_audit_triggered,
            reopened_archived=len(reopened),
        )
        return self._account_snapshot(facts)
