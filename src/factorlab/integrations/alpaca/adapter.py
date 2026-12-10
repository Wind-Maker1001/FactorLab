"""Official Paper execution and restart recovery; no local fill authority."""
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import quote
from time import monotonic

from factorlab.trading.contracts import (
    AccountSnapshot, AssetBalance, Market, OrderEvent, OrderIntent, OrderSnapshot,
    OrderStatus as S, OrderType, Position, Side, TERMINAL,
)
from factorlab.trading.control import RiskLimits, RiskRejected
from factorlab.trading.contracts import RiskDecision

from .http import AlpacaError, OutcomeUnknown
from .models import AlpacaAccount, instant, order_parameters, maintenance_rate, opening_maintenance_per_share
from .storage import AlpacaStore

D = Decimal
Z = D("0")
CORPORATE_ACTIVITY_TYPES = frozenset({'DIV', 'DIVNRA', 'DIVFEE', 'SSP', 'SSO', 'REORG'})
STATUS = {
    "new": S.SUBMITTED, "accepted": S.SUBMITTED, "pending_new": S.SUBMITTED,
    "accepted_for_bidding": S.SUBMITTED, "pending_cancel": S.SUBMITTED,
    "pending_replace": S.SUBMITTED, "stopped": S.SUBMITTED, "suspended": S.SUBMITTED,
    "calculated": S.SUBMITTED, "partially_filled": S.PARTIALLY_FILLED,
    "filled": S.FILLED, "canceled": S.CANCELED, "expired": S.CANCELED,
    "rejected": S.REJECTED, "replaced": S.CANCELED, "done_for_day": S.SUBMITTED,
}


class OrderNotFound(AlpacaError):
    pass


def order_status(row):
    status = STATUS[row["status"]]
    if status == S.SUBMITTED and D(row["filled_qty"]) > 0:
        return S.PARTIALLY_FILLED
    return status


def intent_from_order(row):
    if row["type"] not in {"market", "limit"} or row["qty"] is None:
        raise ValueError(
            f"Alpaca order cannot be projected: id={row['id']}, type={row['type']}, qty={row['qty']}; "
            "only quantity-based market/limit history is supported; reconciliation incomplete")
    return OrderIntent(Market.ALPACA_US_EQUITY, row["symbol"], Side(row["side"].upper()),
                       OrderType(row["type"].upper()), D(row["qty"]),
                       D(row["limit_price"]) if row["limit_price"] else None,
                       row["client_order_id"], row["time_in_force"].upper(),
                       extended_hours=row.get('extended_hours', False))


class AlpacaAdapter:
    maintenance_rate = staticmethod(maintenance_rate)
    opening_maintenance_per_share = staticmethod(opening_maintenance_per_share)

    def __init__(self, http, store, *, limits=RiskLimits(), calendar=None,
                 clock=lambda: datetime.now(timezone.utc),
                 recovery_overlap=timedelta(days=1), history_pages=1):
        self.http = http
        self.store = store if isinstance(store, AlpacaStore) else AlpacaStore(store)
        self.limits = limits
        self.calendar, self.clock = calendar, clock
        self.reconciled = False
        self._asset_cache = {}
        if recovery_overlap <= timedelta(0) or history_pages < 1:
            raise ValueError('positive recovery overlap and history page budget required')
        self.recovery_overlap = recovery_overlap
        self.history_pages = history_pages

    def read_account_details(self):
        account = AlpacaAccount.from_payload(self.http.request("GET", "/v2/account"))
        with self.store.transaction():
            identity = self.store.get("account_id")
            if identity is not None and identity != account.account_id:
                raise ValueError("persisted Alpaca account identity mismatch")
            self.store.put("account_id", account.account_id)
        return account

    def read_asset(self, symbol, *, refresh=False):
        now = monotonic()
        cached = self._asset_cache.get(symbol)
        if not refresh and cached is not None and now - cached[0] < 60:
            return dict(cached[1])
        asset = self.http.request("GET", "/v2/assets/" + quote(symbol, safe=""))
        if symbol not in self._asset_cache and len(self._asset_cache) >= 1024:
            del self._asset_cache[next(iter(self._asset_cache))]
        self._asset_cache[symbol] = (now, dict(asset))
        return asset

    def _lookup(self, client_id):
        try:
            return self.http.request("GET", "/v2/orders:by_client_order_id",
                                     params={"client_order_id": client_id})
        except AlpacaError as error:
            if error.status == 404:
                raise OrderNotFound(404) from None
            raise

    def _event(self, row, previous=None, *, advance=True):
        quantity = D(row["filled_qty"])
        cursor_key = "priced-event:" + row["client_order_id"]
        cursor = self.store.get(cursor_key) or {"quantity": "0", "amount": "0"}
        old_qty, old_amount = D(cursor["quantity"]), D(cursor["amount"])
        price, status = None, order_status(row)
        if quantity > old_qty:
            executed, amount = self.store.activity_totals(row['id'])
            if executed != quantity:
                self.reconciled = False
                status, quantity = S.UNKNOWN, old_qty
            else:
                price = (amount - old_amount) / (quantity - old_qty)
                if advance:
                    self.store.put(cursor_key, {"quantity": str(quantity), "amount": str(amount)})
        return OrderEvent(row["client_order_id"], row["id"], status, quantity, price,
                          instant(row["updated_at"] or row["created_at"]), "alpaca-paper-rest",
                          f"{row['id']}:{row['updated_at']}:{status.value}:{quantity}:{price}")

    def _apply(self, row, *, activities=None, emit=True):
        if row.get("asset_class", "us_equity") != "us_equity":
            self.reconciled = False
            raise ValueError(f"unsupported Alpaca order asset_class: id={row['id']}, asset_class={row['asset_class']}")
        key = row["client_order_id"]
        if activities is None:
            if D(row['filled_qty']) > self.store.activity_totals(row['id'])[0]:
                self._ingest_activities(after=(instant(row['submitted_at']) - self.recovery_overlap).isoformat())
            activities = ()
        with self.store.transaction():
            for activity in activities:
                self.store.activity(activity)
            old = self.store.order(key)
            if old is None:
                intent = intent_from_order(row)
                self.store.admit(intent, D(row["limit_price"] or "0"))
                previous = None
            else:
                intent, previous, _, _ = old
                if intent != intent_from_order(row):
                    raise ValueError("official order differs from persisted intent")
            if previous is not None:
                if previous["id"] != row["id"]:
                    raise ValueError("exchange order identity changed")
                if (instant(row["updated_at"] or row["created_at"]) <
                        instant(previous["updated_at"] or previous["created_at"])):
                    return self._event(previous, previous, advance=emit)
                if D(row["filled_qty"]) < D(previous["filled_qty"]):
                    raise ValueError("official cumulative fill regression")
                if order_status(previous) in TERMINAL and order_status(row) not in TERMINAL:
                    if D(row["filled_qty"]) == D(previous["filled_qty"]):
                        return self._event(previous, previous, advance=emit)
                    raise ValueError("terminal order returned to an open status")
                if order_status(previous) == S.FILLED and order_status(row) != S.FILLED:
                    return self._event(previous, previous, advance=emit)
            filled = D(row["filled_qty"])
            if not filled.is_finite() or filled < 0 or filled > intent.quantity:
                raise ValueError("invalid official cumulative fill")
            if (order_status(row) == S.FILLED) != (filled == intent.quantity):
                raise ValueError("official FILLED status and quantity disagree")
            if filled and (row["filled_avg_price"] is None or D(row["filled_avg_price"]) <= 0):
                raise ValueError("official fill requires a positive average price")
            event = self._event(row, previous, advance=emit)
            if previous != row or old is not None and old[2]:
                self.store.save_order(key, row)
            if previous is None or D(previous["filled_qty"]) != filled:
                self.reconciled = False
            if event.status == S.PARTIALLY_FILLED:
                self.store.put("partial:" + key, {field: row[field] for field in
                                                 ("id", "client_order_id", "filled_qty", "filled_avg_price", "updated_at")})
            return event

    def query_order(self, client_order_id):
        rejection = self.store.get("rejection:" + client_order_id)
        if rejection is not None and self.store.order(client_order_id)[1] is None:
            return OrderEvent(client_order_id, None, S.REJECTED, Z, None,
                              instant(rejection["time"]), "alpaca-paper-http",
                              "http-rejection:" + client_order_id)
        return self._apply(self._lookup(client_order_id))

    def read_order_details(self, client_order_id):
        """Authoritative cumulative facts, independent of any consumer's event cursor.

        filled_avg_price is the broker's rounded cumulative average. Consumers
        needing execution-exact cash flows use read_order_executions instead.
        """
        self._apply(self._lookup(client_order_id), emit=False)
        return self.stored_order_details(client_order_id)

    def stored_order_details(self, client_order_id):
        return self._order_details(self.store.order(client_order_id)[1])

    @staticmethod
    def _order_details(row):
        return {"client_order_id": row["client_order_id"], "exchange_order_id": row["id"],
                "status": order_status(row), "filled_quantity": D(row["filled_qty"]),
                "filled_avg_price": D(row["filled_avg_price"]) if row["filled_avg_price"] else None,
                "cumulative_filled_notional": D(row["filled_qty"]) * D(row["filled_avg_price"] or "0"),
                "observed_at": instant(row["updated_at"] or row["created_at"])}

    def read_order_executions(self, client_order_id):
        row = self._lookup(client_order_id)
        self._apply(row, emit=False)
        return self.store.activities(order_id=row['id'])

    def _reject(self, reason, *, cause_code=None):
        details = {} if cause_code is None else {'cause_code': cause_code, 'scope': 'ACCOUNT'}
        raise RiskRejected(RiskDecision(False, reason, details))

    def _positions(self):
        rows = self.http.request("GET", "/v2/positions")
        for row in rows:
            if row.get("asset_class", "us_equity") != "us_equity":
                self.reconciled = False
                raise ValueError(f"unsupported Alpaca position asset_class: symbol={row['symbol']}, asset_class={row['asset_class']}")
        return rows

    def read_account(self):
        return self._snapshot(self.read_account_details())

    def risk_account(self, account):
        """Read official external cash activities independently of sleeve transfers."""
        import json
        from factorlab.trading.cash_flow import cash_flow_checkpoint
        from factorlab.trading.storage import decode, dumps

        saved = self.store.get('external_cash_flow')
        previous = None if saved is None else decode(saved)
        end = account.official_observed_at or account.observed_at
        if previous is not None and end < previous['through']:
            return replace(account, cumulative_external_cash_flow=None)
        # Non-trade activities expose settlement dates, not execution timestamps.
        overlap = timedelta(days=7)
        reference = end if previous is None else previous['through']
        start = (reference - overlap).replace(hour=0, minute=0, second=0, microsecond=0)
        try:
            rows = self._activity_pages('/v2/account/activities',
                                        {'after': start.isoformat(), 'until': end.isoformat()})
        except AlpacaError:
            return replace(account, cumulative_external_cash_flow=None)
        records = []
        for row in rows:
            kind = row['activity_type']
            if kind in {'JNL', 'JNLC', 'JNLS', 'ACATS'}:
                # Journal corrections and in-kind transfers cannot be valued as
                # external cash from the activity type alone.
                return replace(account, cumulative_external_cash_flow=None)
            if kind not in {'CSD', 'CSW', 'ACATC'}:
                continue
            date = row['date']
            at = instant(date + 'T00:00:00Z' if len(date) == 10 else date)
            if start <= at <= end:
                records.append((row['id'], at, D(row['net_amount'])))
        state = cash_flow_checkpoint(previous, records, start=start, end=end,
                                     retain_from=(end - overlap).replace(
                                         hour=0, minute=0, second=0, microsecond=0))
        context = nullcontext() if self.store.db.in_transaction else self.store.transaction()
        with context:
            self.store.put('external_cash_flow', json.loads(dumps(state)))
        return replace(account, cumulative_external_cash_flow=state['total'])

    def _snapshot(self, facts, *, recovered_orders=None):
        rows = self._positions()
        requirements, initial_requirements = {}, {}
        if facts.multiplier is not None and facts.multiplier >= D(2):
            for row in rows:
                asset = self.read_asset(row['symbol'])
                initial_requirements[row['symbol']] = (D('.5') if asset['marginable'] else D(1))
                if asset.get('maintenance_margin_requirement') is not None:
                    requirements[row['symbol']] = maintenance_rate(D(row['current_price']),
                        short=D(row['qty']) < Z,
                        asset_requirement=D(str(asset['maintenance_margin_requirement'])))
        orders, reserved = [], Z
        official_ids = set()
        if recovered_orders is None:
            recovered_orders = self.store.active_orders()
        for _, (intent, row, uncertain, price) in recovered_orders:
            if row is None and (self.store.get("rejection:" + intent.client_order_id) is not None
                                or self.store.get('rate-limited:' + intent.client_order_id) is not None):
                continue
            if row is not None and order_status(row) in TERMINAL and not uncertain:
                continue
            if row is not None and order_status(row) not in TERMINAL:
                official_ids.add(intent.client_order_id)
            quantity = D(row["filled_qty"]) if row else Z
            status = S.UNKNOWN if uncertain else order_status(row)
            orders.append(OrderSnapshot(intent, status, quantity, Z, row["id"] if row else None, uncertain))
            if intent.side == Side.BUY:
                reserved += (intent.quantity - quantity) * D(price)
        return AccountSnapshot(Market.ALPACA_US_EQUITY, facts.account_id,
                               (AssetBalance("USD", facts.cash, reserved),),
                               tuple(Position(p["symbol"], D(p["qty"]), D(p["avg_entry_price"]),
                                              D(p["current_price"]), "USD",
                                              None if p.get("qty_available") is None else D(p["qty_available"]))
                                     for p in rows),
                               tuple(orders), facts.observed_at, self.reconciled,
                               official_equity=facts.equity, official_cash=facts.cash,
                               official_available=min(facts.cash, facts.buying_power),
                               initial_margin=facts.initial_margin,
                               official_order_ids=tuple(sorted(official_ids)),
                               buying_power=facts.buying_power,
                               regt_buying_power=facts.regt_buying_power,
                               non_marginable_buying_power=facts.non_marginable_buying_power,
                               maintenance_margin=facts.maintenance_margin,
                               margin_multiplier=facts.multiplier,
                               shorting_enabled=facts.shorting_enabled,
                               maintenance_requirements=requirements,
                               initial_requirements=initial_requirements)

    def _admission(self, intent, price, account, facts, *, asset, enforce_sellable=False, margin_policy=None):
        if (facts.status != "ACTIVE" or facts.account_blocked or facts.trading_blocked
                or facts.trade_suspended_by_user):
            self._reject("ACCOUNT_BLOCKED")
        unresolved = any(uncertain and self.store.get("rejection:" + key) is None
                         and self.store.get('rate-limited:' + key) is None
                         for key, (_, _, uncertain, _) in self.store.active_orders())
        if not self.reconciled or unresolved or any(o.reconcile_required for o in account.open_orders):
            cause = ('UNCERTAIN_ORDER' if unresolved else
                     'ORDER_RECONCILIATION_REQUIRED' if any(o.reconcile_required for o in account.open_orders)
                     else 'ACCOUNT_RECONCILIATION_UNCONFIRMED')
            self._reject("RECONCILE_REQUIRED", cause_code=cause)
        order_parameters(intent, asset)
        current = sum((p.quantity for p in account.positions if p.instrument_id == intent.instrument_id), Z)
        delta = intent.quantity if intent.side == Side.BUY else -intent.quantity
        reserved = sum((o.intent.quantity - o.cumulative_filled_quantity for o in account.open_orders
                        if o.intent.instrument_id == intent.instrument_id and o.intent.side == intent.side), Z)
        remaining = max(Z, abs(current) - reserved)
        if enforce_sellable:
            available = next((p.available_quantity for p in account.positions
                              if p.instrument_id == intent.instrument_id), None)
            if available is not None:
                remaining = min(remaining, abs(available))
        reducing = current * delta < 0 and intent.quantity <= remaining
        projected = current + (reserved if intent.side == Side.BUY else -reserved)
        if current * delta < 0:
            projected = min(projected, remaining) if current > Z else max(projected, -remaining)
        if not reducing and intent.quantity * price > self.limits.max_order_notional:
            self._reject('ORDER_NOTIONAL_LIMIT')
        if intent.extended_hours:
            if self.calendar is None:
                raise ValueError('extended-hours admission requires the official session calendar')
            phase = self.calendar.phase_at(self.clock()).phase
            if phase not in {'OVERNIGHT', 'PRE_MARKET', 'REGULAR', 'POST_MARKET'}:
                self._reject('OUTSIDE_TRADING_PHASE')
            if phase == 'OVERNIGHT':
                attributes = asset.get('attributes', ())
                if (not asset.get('overnight_tradable', 'overnight_tradable' in attributes)
                        or asset.get('overnight_halted', 'overnight_halted' in attributes)):
                    self._reject('ASSET_NOT_OVERNIGHT_TRADABLE')
                if not reducing:
                    if facts.multiplier is not None and facts.multiplier >= D(2):
                        power = min(facts.buying_power, facts.regt_buying_power or Z,
                                    max(Z, facts.equity - (facts.initial_margin or Z)) * D(2))
                    else:
                        power = min(facts.buying_power, facts.cash)
                    if intent.quantity * price > power:
                        self._reject('INSUFFICIENT_OVERNIGHT_BUYING_POWER')
        if margin_policy is not None or reducing and current < Z:
            if not reducing:
                if facts.multiplier is None or facts.multiplier < D(2) or facts.equity < D(2000):
                    self._reject('MARGIN_ACCOUNT_REQUIRED')
                if not asset.get('marginable', False):
                    self._reject('ASSET_NOT_MARGINABLE')
                if projected + delta < Z:
                    if not margin_policy.allow_short or not facts.shorting_enabled:
                        self._reject('SHORTING_NOT_AUTHORIZED')
                    if not (asset.get('shortable', False) and asset.get('easy_to_borrow', False)):
                        self._reject('ASSET_NOT_BORROWABLE')
                    if intent.quantity != intent.quantity.to_integral_value():
                        self._reject('FRACTIONAL_SHORT_UNSUPPORTED')
                if intent.quantity * price > facts.buying_power:
                    self._reject('INSUFFICIENT_BUYING_POWER')
            return
        if intent.side == Side.SELL:
            owned = sum((p.quantity for p in account.positions if p.instrument_id == intent.instrument_id), Z)
            reserved = sum((o.intent.quantity - o.cumulative_filled_quantity for o in account.open_orders
                            if o.intent.instrument_id == intent.instrument_id and o.intent.side == Side.SELL), Z)
            available = None
            if enforce_sellable:
                available = next((p.available_quantity for p in account.positions
                                  if p.instrument_id == intent.instrument_id), None)
            if intent.quantity > owned - reserved or (available is not None and intent.quantity > available):
                self._reject("INSUFFICIENT_INVENTORY")
            return
        amount = intent.quantity * price
        reserved_cash = Z
        for key, (other, row, uncertain, reservation) in self.store.orders():
            if row is None and (self.store.get("rejection:" + key) is not None
                                or self.store.get('rate-limited:' + key) is not None):
                continue
            if uncertain or row is None or order_status(row) not in TERMINAL:
                if other.side == Side.BUY:
                    if D(reservation) <= 0:
                        self._reject("UNPRICED_EXTERNAL_ORDER")
                    reserved_cash += (other.quantity - (D(row["filled_qty"]) if row else Z)) * D(reservation)
        if amount > min(facts.cash - reserved_cash, facts.equity):
            self._reject("INSUFFICIENT_BALANCE")
        exposures = {p.instrument_id: abs(p.quantity) * p.mark_price for p in account.positions}
        for key, (other, row, _, reservation) in self.store.orders():
            if row is None and (self.store.get("rejection:" + key) is not None
                                or self.store.get('rate-limited:' + key) is not None):
                continue
            if other.side == Side.BUY and (row is None or order_status(row) not in TERMINAL):
                pending = other.quantity - (D(row["filled_qty"]) if row else Z)
                exposures[other.instrument_id] = exposures.get(other.instrument_id, Z) + pending * D(reservation)
        if exposures.get(intent.instrument_id, Z) + amount > self.limits.max_instrument_exposure:
            self._reject("INSTRUMENT_EXPOSURE_LIMIT")
        if sum(exposures.values(), Z) + amount > min(self.limits.account_budget, facts.equity):
            self._reject("ACCOUNT_BUDGET_LIMIT")

    def prepare_order_admission(self, intent, *, reservation_price=None, risk_admission=None):
        """Prepare original adapter identity/rate reservation without POST or local admission.

        Caller retains account ownership through the enclosing account event.
        Official GET refresh remains separate from the prepared economic effect.
        """
        from factorlab.trading.storage import dumps
        if self.store.order(intent.client_order_id) is not None:
            raise ValueError('original adapter identity already admitted; GET recovery required')
        order_parameters(intent, self.read_asset(intent.instrument_id))
        price = intent.limit_price if intent.limit_price is not None else reservation_price
        if price is None or not isinstance(price, D) or not price.is_finite() or price <= 0:
            raise ValueError('market orders require an explicit positive reservation_price')
        account, facts = self.recover(with_details=True)
        if self.store.order(intent.client_order_id) is not None:
            raise ValueError('original adapter identity discovered during recovery; GET recovery required')
        margin_policy = None if risk_admission is None else risk_admission(account)
        asset = self.read_asset(intent.instrument_id, refresh=True)
        with self.store.transaction():
            self._admission(intent, price, account, facts, asset=asset, enforce_sellable=risk_admission is not None,
                            margin_policy=margin_policy)
            at = datetime.now(timezone.utc).timestamp()
            recent = [t for t in self.store.get('submissions') or [] if at - t < 60]
            if len(recent) >= self.limits.orders_per_minute:
                self._reject('ORDER_RATE_LIMIT')
            return dict(domain='alpaca', client_order_id=intent.client_order_id,
                        intent=dumps(intent), reservation=str(price), submissions=[*recent, at])

    def submit_order(self, intent, *, reservation_price=None, risk_admission=None):
        old = self.store.order(intent.client_order_id)
        if old:
            if old[0] != intent:
                raise ValueError("client_order_id reused with different intent")
            retry = self.store.get('rate-limited:' + intent.client_order_id)
            if retry is None:
                return self.query_order(intent.client_order_id)
            try:
                return self._apply(self._lookup(intent.client_order_id))
            except OrderNotFound:
                if self.clock().timestamp() < retry['retry_at']:
                    raise OutcomeUnknown('Alpaca submission cooldown') from None
        if self.store.db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='dr_replay_identity'").fetchone():
            raise PermissionError('replicated Alpaca execution remains disabled')
        price = intent.limit_price if intent.limit_price is not None else reservation_price
        if price is None or not isinstance(price, D) or not price.is_finite() or price <= 0:
            raise ValueError("market orders require an explicit positive reservation_price")
        # REST refresh before admission includes orders placed outside this process.
        account, facts = self.recover(with_details=True)
        margin_policy = None if risk_admission is None else risk_admission(account)
        asset = self.read_asset(intent.instrument_id, refresh=True)
        params = order_parameters(intent, asset)
        with self.store.transaction():
            self._admission(intent, price, account, facts, asset=asset, enforce_sellable=risk_admission is not None,
                            margin_policy=margin_policy)
            now = datetime.now(timezone.utc).timestamp()
            recent = [t for t in self.store.get("submissions") or [] if now - t < 60]
            if len(recent) >= self.limits.orders_per_minute:
                self._reject("ORDER_RATE_LIMIT")
            recent.append(now)
            self.store.put("submissions", recent)
            if old:
                self.store.put('rate-limited:' + intent.client_order_id, None)
                self.store.db.execute('UPDATE alpaca_orders SET reservation=?,uncertain=1 WHERE client_id=?',
                                      (str(price), intent.client_order_id))
            else:
                self.store.admit(intent, price)
        self.reconciled = False
        try:
            row = self.http.request("POST", "/v2/orders", body=params)
        except OutcomeUnknown:
            self.reconciled = False
            raise
        except AlpacaError as error:
            if error.status == 429:
                attempts = retry['attempts'] + 1 if old else 1
                with self.store.transaction():
                    if attempts < 3:
                        self.store.put('rate-limited:' + intent.client_order_id,
                                       {'retry_at': self.clock().timestamp() + 60, 'attempts': attempts})
                    else:
                        self.store.put('rate-limited:' + intent.client_order_id, None)
                        self.store.put('rejection:' + intent.client_order_id,
                                       {'status': 429, 'time': self.clock().isoformat()})
                self.reconciled = False
                raise
            message = (error.message or "").lower()
            duplicate_identity = "client_order_id" in message and any(
                marker in message for marker in ("unique", "duplicate", "already"))
            if error.status in {408, 409} or (
                    error.status == 422 and (not message or duplicate_identity)):
                self.reconciled = False
                raise OutcomeUnknown("query persisted client_order_id before any replacement") from None
            with self.store.transaction():
                self.store.put("rejection:" + intent.client_order_id,
                               {"status": error.status, "time": datetime.now(timezone.utc).isoformat()})
            self.reconciled = False
            raise
        return self._apply(row)

    def cancel_order(self, client_order_id):
        row = self._lookup(client_order_id)
        self._apply(row, emit=False)
        if order_status(row) not in TERMINAL:
            with self.store.transaction():
                self.store.uncertain(client_order_id)
            self.reconciled = False
            try:
                self.http.request("DELETE", "/v2/orders/" + quote(row["id"], safe=""))
            except AlpacaError as error:
                if error.status not in {404, 422}:
                    raise
            return self.query_order(client_order_id)
        return self._apply(row, activities=())

    def read_activities(self, *, after=None):
        filters = {} if after is None else {'after': after}
        return self._activity_pages('/v2/account/activities/FILL', filters)

    def read_account_activities(self, *, after):
        return self._activity_pages('/v2/account/activities', {'after': after})

    def read_corporate_activities(self, *, after):
        """Official nontrade receipts; dividend qty is eligibility, not new shares."""
        # Paper rejects SSP as a query filter despite documenting it as a receipt type.
        rows = self.read_account_activities(after=after)
        return tuple(row for row in rows if row['activity_type'] in CORPORATE_ACTIVITY_TYPES)

    def _iter_activity_pages(self, path, filters):
        token = None
        for _ in range(10000):
            params = {'direction': 'asc', 'page_size': 100, **filters}
            if token:
                params['page_token'] = token
            page = self.http.request('GET', path, params=params)
            yield page
            if len(page) < 100:
                return
            next_token = page[-1]['id']
            if next_token == token:
                raise ValueError('activity pagination did not advance')
            token = next_token
        raise ValueError('activity pagination budget exceeded')

    def _activity_pages(self, path, filters):
        return tuple(row for page in self._iter_activity_pages(path, filters) for row in page)

    def _ingest_activities(self, *, after=None, until=None, checkpoint=None):
        filters = {key: value for key, value in {'after': after, 'until': until}.items() if value is not None}
        for page in self._iter_activity_pages('/v2/account/activities/FILL', filters):
            with self.store.transaction():
                for row in page:
                    self.store.activity(row)
                if checkpoint is not None and len(page) < 100:
                    self.store.put('recovery-through', checkpoint)

    def _history_step(self, end):
        """Revisit old event-time history without treating IDs as a change feed."""
        state = self.store.get('history-sweep') or {'until': end, 'token': None, 'round': 0}
        for _ in range(self.history_pages):
            params = {'direction': 'asc', 'page_size': 100, 'until': state['until']}
            if state['token'] is not None:
                params['page_token'] = state['token']
            page = self.http.request('GET', '/v2/account/activities/FILL', params=params)
            token = page[-1]['id'] if len(page) == 100 else None
            if token is not None and token == state['token']:
                raise ValueError('activity pagination did not advance')
            finished = len(page) < 100
            next_state = {'until': end if finished else state['until'], 'token': token,
                          'round': state['round'] + int(finished),
                          'completed_at': end if finished else state.get('completed_at')}
            with self.store.transaction():
                for row in page:
                    self.store.activity(row)
                self.store.put('history-sweep', next_state)
            state = next_state
            if finished:
                break

    def _all_orders(self, **filters):
        return list(self._iter_orders(**filters))

    def _iter_orders(self, *, after=None, status='all'):
        until = None
        for _ in range(10000):
            params = {"status": status, "limit": 500, "direction": "desc", "nested": "false"}
            if after is not None:
                params['after'] = after
            if until:
                params["until"] = until
            page = self.http.request("GET", "/v2/orders", params=params)
            yield from page
            if len(page) < 500:
                return
            # Overlap the last timestamp group: `until` is exclusive, and a
            # page may cut through several orders sharing its oldest timestamp.
            timestamps = list(dict.fromkeys(row["submitted_at"] for row in page))
            if len(timestamps) < 2:
                # FIXME: timestamp-only history cannot prove coverage of a saturated page.
                raise ValueError(
                    f"Alpaca history cursor saturated: 500 orders at submitted_at={timestamps[0]}; "
                    "reconciliation incomplete, execution blocked")
            next_until = timestamps[-2]
            if next_until == until:
                raise ValueError("order pagination boundary ambiguous; reconciliation required")
            until = next_until
        raise ValueError("order pagination budget exceeded")

    def recover(self, *, after=None, with_details=False, with_orders=False, full=False):
        """Incremental convergence; explicit full recovery retains complete history."""
        self.reconciled = False
        self.read_account_details()
        through = self.store.get('recovery-through')
        end = self.clock().astimezone(timezone.utc).isoformat()
        floor = after
        if floor is None and through is not None and not full:
            floor = (instant(through) - self.recovery_overlap).isoformat()
        self._ingest_activities(after=floor, until=end)
        filters = {} if floor is None else {'after': floor}
        for row in self._iter_orders(**filters):
            self._apply(row, activities=(), emit=False)
        if floor is not None:
            for row in self._iter_orders(status='open'):
                self._apply(row, activities=(), emit=False)
        absent = set()
        repair_floor = None
        for key, (_, row, uncertain, _) in self.store.orders(pending=True):
            if row is None and (self.store.get('rejection:' + key) is not None
                                or self.store.get('rate-limited:' + key) is not None):
                continue
            try:
                total_qty, total_amount = self.store.activity_totals(row['id']) if row is not None else (Z, Z)
                matches = (row is not None and total_qty == D(row['filled_qty']) and
                           abs(total_amount - total_qty * D(row['filled_avg_price'] or '0')) <= total_qty * D('0.0001'))
                if row is not None and not uncertain and order_status(row) in TERMINAL and matches:
                    current = row
                else:
                    current = self._lookup(key)
                    self._apply(current, activities=(), emit=False)
                if D(current['filled_qty']) > self.store.activity_totals(current['id'])[0]:
                    start = instant(current['submitted_at']) - self.recovery_overlap
                    repair_floor = start if repair_floor is None else min(repair_floor, start)
            except OrderNotFound:
                absent.add(key)
        if repair_floor is not None:
            self._ingest_activities(after=repair_floor.isoformat(), until=end)
        # The second pass covers fills published while order facts were being read.
        self._ingest_activities(after=floor, until=end, checkpoint=end)
        if through is not None and not full and after is None:
            self._history_step(end)
        for order_id in list(self.store.pending_activity_orders()):
            saved = self.store.order_by_exchange(order_id)
            if saved is not None and saved[1][1] is not None:
                row = saved[1][1]
                if not saved[1][2] and D(row['filled_qty']) == self.store.activity_totals(order_id)[0]:
                    continue
            if saved is None or saved[0] not in absent:
                path = '/v2/orders/' + quote(order_id, safe='')
                row = self.http.request('GET', path) if saved is None else self._lookup(saved[0])
                if row['id'] != order_id:
                    raise ValueError('Alpaca requested exchange order identity mismatch')
                self._apply(row, activities=(), emit=False)
        complete = True
        for key, (_, row, uncertain, _) in self.store.orders(pending=True):
            ignored = row is None and (self.store.get('rejection:' + key) is not None
                                       or self.store.get('rate-limited:' + key) is not None)
            valid = bool(ignored)
            if row is not None and not uncertain and key not in absent:
                qty, amount = self.store.activity_totals(row['id'])
                valid = (D(row['filled_qty']) == qty and
                         abs(amount - qty * D(row['filled_avg_price'] or '0')) <= qty * D('0.0001'))
            with self.store.transaction():
                self.store.mark_reconciled(key, valid)
            complete = complete and valid
        self.reconciled = complete
        facts = self.read_account_details()
        snapshot = self._snapshot(facts)
        if with_orders:
            changes = self.store.db.total_changes
            def read_order(client_id):
                if self.store.db.total_changes != changes:
                    raise ValueError('Alpaca recovery observation changed before consumption')
                saved = self.store.order(client_id)
                if client_id in absent or saved is None or saved[1] is None or saved[2]:
                    raise OrderNotFound(404)
                row = saved[1]
                return self._order_details(row), self.store.activities(order_id=row['id'])
            return snapshot, read_order
        if with_details:
            return snapshot, facts
        return snapshot

    def on_trade_update(self, message):
        """Push messages trigger authoritative queries; duplicates never book a fill."""
        data = message["data"]
        event = self.query_order(data["order"]["client_order_id"])
        self.recover()
        return event

    def ledger_summary(self):
        """Execution cash flows and positions, counted once per official activity ID.

        These are fill deltas, not account cash: deposits, fees and other account
        activities are reconciled separately against the official account snapshot.
        """
        cash_flow, positions = Z, {}
        for row in self.store.activities():
            sign = D("1") if row["side"] == "buy" else D("-1")
            quantity, price = D(row["qty"]), D(row["price"])
            positions[row["symbol"]] = positions.get(row["symbol"], Z) + sign * quantity
            cash_flow -= sign * quantity * price
        return {"cash_flow": cash_flow, "positions": positions,
                "activity_count": len(self.store.activities())}

    def close(self):
        self.store.close()
