"""Alpaca facts-to-portfolio bridge; networking stays in the official adapter."""
from datetime import datetime, timezone
from decimal import Decimal as D
from hashlib import sha256

from factorlab.trading.contracts import OrderEvent, OrderExecution, OrderStatus, Side
from .models import instant, maintenance_rate, opening_maintenance_per_share
from factorlab.trading.control import RiskRejected
from factorlab.trading.portfolio_execution import (
    ExecutionQuote, OrderAbsent, PortfolioExecutor, SubmissionNotAttempted,
)
from factorlab.trading.storage import decode, dumps


def portfolio_quote(quote, *, instrument_id, symbol):
    """Bind ALP-E02 InstrumentQuote to an explicit stable-ID/vendor-symbol pair."""
    if quote.instrument.instrument_id != instrument_id or quote.instrument.symbol != symbol:
        raise ValueError('execution quote identity mapping mismatch')
    session = quote.session.date().isoformat() if quote.session is not None else ''
    return ExecutionQuote(symbol, quote.bid, quote.ask, quote.event_at, quote.received_at,
        session, quote.source + ':' + quote.feed, quote.valid,
        ','.join(quote.validity_reasons), tuple(quote.decision_window))


class AlpacaPortfolioAdapter:
    """Use execution activities, not a different consumer's incremental cursor.

    order_not_found is ALP-E01's public OrderNotFound exception type. It is
    injected so offline tests use the same boundary without a second HTTP client.
    PortfolioStore owns the consumed cumulative notional across process restarts.
    """

    maintenance_rate = staticmethod(maintenance_rate)
    opening_maintenance_per_share = staticmethod(opening_maintenance_per_share)

    def __init__(self, adapter, store, *, order_not_found, rejection_error=(),
                 clock=lambda: datetime.now(timezone.utc)):
        self.adapter, self.store = adapter, store
        self.order_not_found, self.rejection_error, self.clock = order_not_found, rejection_error, clock

    def read_account(self):
        # Original-order recovery can observe a fill after the runner's initial
        # account recovery, invalidating its inventory/cash admission snapshot.
        return self.adapter.recover()

    def risk_account(self, account):
        return self.adapter.risk_account(account)

    def observe_recovery(self):
        """Import exactly the original orders seen by the account recovery turn."""
        account, read_order = self.adapter.recover(with_orders=True)
        def query_order(client_order_id):
            return self.query_order(client_order_id, read_order=read_order)
        return account, query_order

    def recovery_candidates(self, account_id, *, refresh):
        """Select active originals and newly ingested fills without consuming prices."""
        changes = getattr(self.adapter.store, 'activity_changes', None)
        if changes is None:
            return None
        if refresh:
            account = self.adapter.recover()
            if account.account_id != account_id:
                raise ValueError('matching official account required')
        db = self.store.db
        db.execute('CREATE TABLE IF NOT EXISTS portfolio_alpaca_recovery(account TEXT PRIMARY KEY,payload TEXT NOT NULL)')
        row = db.execute('SELECT payload FROM portfolio_alpaca_recovery WHERE account=?', (account_id,)).fetchone()
        from json import loads
        checkpoint, changed = changes(None if row is None else decode(loads(row[0])))
        active = {order['record'].snapshot.intent.client_order_id
                  for _, order in self.store.active_orders(account_id)}
        def originals():
            from itertools import chain
            for key in chain(active, (key for key in changed if key not in active)):
                row = db.execute('SELECT o.plan FROM portfolio_orders o JOIN portfolio_plans p ON p.id=o.plan '
                                 'WHERE o.id=? AND p.account=?', (key, account_id)).fetchone()
                if row is not None:
                    yield row[0], key
        return originals(), (account_id, checkpoint)

    def commit_recovery(self, checkpoint):
        """Commit inspected ingestion progress with the portfolio's economic writes."""
        account_id, frontier = checkpoint
        self.store.db.execute('INSERT INTO portfolio_alpaca_recovery VALUES (?,?) '
            'ON CONFLICT(account) DO UPDATE SET payload=excluded.payload', (account_id, dumps(frontier)))

    def query_order(self, client_order_id, *, read_order=None):
        try:
            if read_order is None:
                details = self.adapter.read_order_details(client_order_id)
                executions = self.adapter.read_order_executions(client_order_id)
            else:
                details, executions = read_order(client_order_id)
        except self.order_not_found:
            return self._absent_order(client_order_id)
        return self._project_order(client_order_id, details, executions)

    def _absent_order(self, client_order_id):
        rejection = self.adapter.store.get('rejection:' + client_order_id)
        if rejection is not None:
            order = self.store.portfolio_order(client_order_id)
            return OrderEvent(client_order_id, None, OrderStatus.REJECTED, D(0), None,
                order['record'].observed_at, 'alpaca-paper-http-rejection:' + str(rejection['status']),
                'alpaca-paper-http-rejection:' + client_order_id)
        retry = self.adapter.store.get('rate-limited:' + client_order_id)
        if retry is not None and self.adapter.clock().timestamp() >= retry['retry_at']:
            from factorlab.trading.portfolio_execution import OrderRetryEligible
            raise OrderRetryEligible(client_order_id) from None
        # An existing admission record plus REST 404 remains uncertain.
        if self.adapter.store.order(client_order_id) is None:
            raise SubmissionNotAttempted(client_order_id) from None
        raise OrderAbsent(client_order_id) from None

    def _project_order(self, client_order_id, details, executions):
        if details['client_order_id'] != client_order_id:
            raise ValueError('Alpaca client order identity mismatch')
        order = self.store.portfolio_order(client_order_id)
        intent = order['record'].snapshot.intent
        unique = {}
        for execution in executions:
            identity = execution['id']
            if identity in unique and unique[identity] != execution:
                raise ValueError('Alpaca execution identity changed')
            side = execution['side'].upper()
            if side == 'SELL_SHORT':
                side = 'SELL'
            if (execution['order_id'] != details['exchange_order_id']
                    or execution['symbol'] != intent.instrument_id
                    or Side(side) != intent.side):
                raise ValueError('Alpaca execution belongs to another instrument or order')
            unique[identity] = execution
        quantity = sum((D(row['qty']) for row in unique.values()), D(0))
        notional = sum((D(row['qty']) * D(row['price']) for row in unique.values()), D(0))
        # Order state and execution activities are asynchronously published.
        # Do not invent an execution price from a rounded cumulative average.
        if quantity != details['filled_quantity']:
            raise TimeoutError('Alpaca execution activities have not reconciled to order quantity')
        previous = order['record'].snapshot.cumulative_filled_quantity
        delta = quantity - previous
        if delta < 0:
            raise ValueError('Alpaca cumulative execution regression')
        amount_delta = notional - order.get('filled_notional', D(0))
        if delta == 0 and amount_delta != 0:
            raise ValueError('Alpaca execution cash flow changed without a new fill')
        price = amount_delta / delta if delta else None
        # The event identity includes the consumer baseline because fill_price
        # describes the delta, not the full cumulative quantity.
        event_id = 'alpaca-portfolio:' + sha256(dumps([
            client_order_id, details['status'], quantity, notional, previous,
            details['observed_at']]).encode()).hexdigest()
        return OrderEvent(client_order_id, details['exchange_order_id'], details['status'],
            quantity, price, details['observed_at'], 'alpaca-paper-execution-activities', event_id,
            cumulative_filled_notional=notional,
            execution_activities=tuple(OrderExecution(row['id'], D(row['qty']),
                D(row['qty']) * D(row['price']), instant(row['transaction_time']))
                for row in sorted(unique.values(), key=lambda row: (row['transaction_time'], row['id'])))
                if intent.extended_hours else ())

    def submit_risk_checked(self, intent, admit):
        return self.submit_order(intent, risk_admission=admit)

    def submit_order(self, intent, *, risk_admission=None):
        price = intent.limit_price
        if price is None:
            price = self.store.portfolio_order(intent.client_order_id)['reservation_price']
        try:
            if risk_admission is None:
                self.adapter.submit_order(intent, reservation_price=price)
            else:
                self.adapter.submit_order(intent, reservation_price=price, risk_admission=risk_admission)
        except RiskRejected as error:
            raise SubmissionNotAttempted(intent.client_order_id) from error
        except self.rejection_error:
            if self.adapter.store.get('rejection:' + intent.client_order_id) is None:
                raise
            return self.query_order(intent.client_order_id)
        return self.query_order(intent.client_order_id)

    def cancel_order(self, client_order_id):
        self.adapter.cancel_order(client_order_id)
        return self.query_order(client_order_id)


class AlpacaPortfolioRunner:
    """Coordinate official account recovery with the market-agnostic executor."""

    def __init__(self, adapter, store, *, order_not_found, rejection_error=(),
                 clock=lambda: datetime.now(timezone.utc)):
        self.adapter, self.store, self.clock = adapter, store, clock
        self.bridge = AlpacaPortfolioAdapter(adapter, store, order_not_found=order_not_found,
                                            rejection_error=rejection_error, clock=clock)
        self.executor = PortfolioExecutor(self.bridge, store, quote_currency='USD', clock=clock)

    def reconcile_account(self, account_id):
        return self.executor.reconcile(account_id, observe=self.bridge.observe_recovery)

    def run_once(self, identity, *, quotes, rules, not_before=None):
        facts = self.adapter.read_account_details()
        request = self.store.plan(identity)['request']
        if facts.account_id != request['account']:
            raise ValueError('Alpaca account differs from persisted portfolio identity')
        refresh = quotes if callable(quotes) else None
        if refresh is not None:
            quotes = refresh()
        return self.executor.run_once(identity, equity=facts.equity, quotes=quotes, rules=rules,
                                      now=self.clock(), not_before=not_before,
                                      refresh_quotes=refresh)

    def report(self, identity, *, adjustments=(), full_history=False):
        facts = self.adapter.read_account_details()
        return self.executor.report(identity, official_equity=facts.equity, adjustments=adjustments,
                                    compact=not full_history)
