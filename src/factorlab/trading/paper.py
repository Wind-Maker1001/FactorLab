"""Small, fully collateralized paper account. No sockets, credentials or live mode."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from typing import Callable

from factorlab.errors import DataQualityError

from .contracts import (
    AccountSnapshot, AssetBalance, EquityMaintenance, FundingEvent, Market, OrderEvent, OrderIntent, OrderSnapshot,
    OrderStatus as S, OrderType, Position, Side, TERMINAL, ZERO, decimal_value,
    funding_identity_key, signed_decimal_value, utc,
)
from .state import OrderRecord, advance, unknown
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .portfolio_risk import EquityMarginPolicy


class InsufficientCollateral(ValueError):
    """A simulated execution cannot be funded with its remaining reservations."""


@dataclass(frozen=True)
class Instrument:
    instrument_id: str
    quote_currency: str
    marginable: bool = True
    shortable: bool = True
    maintenance_requirement: Decimal | None = None
    economic_multiplier: Decimal = Decimal(1)

    def __post_init__(self):
        if not self.instrument_id or self.quote_currency not in {"USD", "USDT"}:
            raise ValueError("instrument requires an explicit USD or USDT quote currency")


@dataclass(frozen=True)
class Quote:
    instrument_id: str
    price: Decimal
    observed_at: datetime

    def __post_init__(self):
        decimal_value(self.price, "price", positive=True)
        utc(self.observed_at)


@dataclass
class PaperState:
    market: Market
    account_id: str
    instruments: dict[str, Instrument]
    cash: dict[str, Decimal]
    fee_rate: Decimal
    orders: dict[str, OrderRecord] = field(default_factory=dict)
    positions: dict[str, Position] = field(default_factory=dict)
    quotes: dict[str, Quote] = field(default_factory=dict)
    confirmations: dict[str, OrderEvent] = field(default_factory=dict)
    submissions: list[datetime] = field(default_factory=list)
    reconciled: bool = True
    kill_switch: bool = False
    sequence: int = 0
    runtime: dict = field(default_factory=dict)
    funding: dict[str, Decimal] = field(default_factory=dict)
    funding_events: dict[str, FundingEvent] = field(default_factory=dict)
    equity_margin: EquityMarginPolicy | None = None
    short_proceeds: dict[str, Decimal] = field(default_factory=dict)


class PaperBroker:
    """Inject into TradingController; the controller owns transactions.

    Equity and crypto spot default to cash purchases and owned-inventory sales.
    Explicit equity_margin enables signed Alpaca USD inventory with policy margin rates.
    USD-M uses linear one-way positions with 100% entry-notional collateral
    and explicit funding settlements, without leverage, liquidation,
    settlement conversion or exchange fee claims.
    """
    def __init__(self, market: Market, account_id: str, instruments: tuple[Instrument, ...],
                 balances: dict[str, Decimal], *, fee_rate: Decimal = Decimal("0.001"),
                 equity_margin: EquityMarginPolicy | None = None,
                 equity_maintenance: EquityMaintenance | None = None):
        if not isinstance(market, Market) or not account_id or not instruments:
            raise ValueError("market, account and instruments required")
        if len({i.instrument_id for i in instruments}) != len(instruments):
            raise ValueError("duplicate instrument")
        decimal_value(fee_rate, "fee_rate")
        if fee_rate >= 1:
            raise ValueError("fee_rate must be less than one")
        for currency, balance in balances.items():
            if currency not in {"USD", "USDT"}:
                raise ValueError("unsupported currency")
            decimal_value(balance, "balance")
        if any(i.quote_currency not in balances for i in instruments):
            raise ValueError("each instrument needs its own quote-currency balance")
        if equity_margin is not None and equity_maintenance is None:
            raise ValueError('equity margin requires explicit broker maintenance calculations')
        self.equity_maintenance = equity_maintenance
        self.state = PaperState(market, account_id, {i.instrument_id: i for i in instruments}, dict(balances), fee_rate)
        if equity_margin is not None:
            from .portfolio_risk import EquityMarginPolicy
            if not isinstance(equity_margin, EquityMarginPolicy) or market != Market.ALPACA_US_EQUITY:
                raise ValueError("equity margin requires ALPACA_US_EQUITY and EquityMarginPolicy")
            if set(balances) != {"USD"} or any(i.quote_currency != "USD" for i in instruments):
                raise ValueError("Alpaca equity margin requires USD settlement")
            self.state.equity_margin = equity_margin
        self.clock: Callable[[], datetime]
        self.record_event: Callable[[OrderEvent], bool]
        self.record_metadata: Callable[[str, dict], bool]
        self.fill_admission = None

    def set_quote(self, quote: Quote) -> None:
        if quote.instrument_id not in self.state.instruments:
            raise ValueError("unknown instrument")
        utc(self.clock())
        if quote.observed_at > self.clock():
            raise ValueError("future quote")
        previous = self.state.quotes.get(quote.instrument_id)
        if previous is not None and quote.observed_at < previous.observed_at:
            raise ValueError("quote time regression")
        self.state.quotes[quote.instrument_id] = quote
        position = self.state.positions.get(quote.instrument_id)
        if position is not None:
            self.state.positions[quote.instrument_id] = replace(position, mark_price=quote.price)

    def _event(self, order_id: str, status: S, filled: Decimal, price: Decimal | None, fee: Decimal) -> OrderEvent:
        self.state.sequence += 1
        return OrderEvent(order_id, f"paper:{order_id}", status, filled, price,
                          self.clock(), "paper", f"paper:{self.state.sequence}", fee)

    def apply(self, event: OrderEvent | FundingEvent) -> bool:
        """Replay a confirmed paper report atomically with the account projection."""
        if isinstance(event, FundingEvent):
            return self.apply_funding(event)
        previous_available = (self.read_account().official_available
                              if self.state.equity_margin is not None else None)
        if not self.record_event(event):
            return False
        record = self.state.orders[event.client_order_id]
        updated = advance(record, event)
        intent = record.snapshot.intent
        delta = event.cumulative_filled_quantity - record.snapshot.cumulative_filled_quantity
        fee = event.cumulative_fee - record.snapshot.cumulative_fee
        position = self.state.positions.get(intent.instrument_id)
        reducing = (position is not None and delta > ZERO and
                    ((intent.side == Side.BUY) != (position.quantity > ZERO)) and
                    delta <= abs(position.quantity))
        if delta:
            price = event.fill_price
            if fee != delta * price * self.state.fee_rate:
                raise ValueError("paper fee does not match incremental fill")
            if intent.order_type == OrderType.LIMIT and (
                (intent.side == Side.BUY and price > intent.limit_price)
                or (intent.side == Side.SELL and price < intent.limit_price)
            ):
                raise ValueError("fill violates limit price")
            self._account_fill(intent, delta, price, fee)
        self.state.orders[event.client_order_id] = updated
        self.state.confirmations[event.client_order_id] = event
        account = self.read_account()
        deficit_reduction = (previous_available is not None and
                             account.official_available >= previous_available and
                             (reducing or event.status in {S.CANCELED, S.REJECTED}))
        reducing_submission = (previous_available is not None and event.status == S.SUBMITTED and
                               self.is_reduction(intent, include_pending=False))
        if self.state.equity_margin is not None and delta and not reducing:
            policy_reason = self.margin_policy_reason()
            if policy_reason is not None:
                raise InsufficientCollateral(policy_reason)
        futures_reduction = self.state.market == Market.BINANCE_USDM and reducing
        if self._insufficient_collateral(account) and not (
                deficit_reduction or reducing_submission or futures_reduction):
            raise InsufficientCollateral("insufficient collateral at simulated fill price")
        return True

    def apply_funding(self, event: FundingEvent) -> bool:
        """Book a confirmed funding settlement without altering fills, fees or positions."""
        if not isinstance(event, FundingEvent):
            raise ValueError("FundingEvent required")
        if self.state.market == Market.BINANCE_SPOT:
            raise DataQualityError("crypto spot has no perpetual funding settlements")
        if event.account_id != self.state.account_id:
            raise DataQualityError("funding event account mismatch")
        if event.asset not in self.state.cash:
            raise DataQualityError(f"unsupported funding asset: {event.asset}")
        existing = self.state.funding_events.get(event.event_id)
        if existing is not None:
            if funding_identity_key(existing) != funding_identity_key(event):
                raise DataQualityError("funding event identity conflict")
            self.record_event(existing)
            return False
        if not self.record_event(event):
            raise DataQualityError("funding journal and account snapshot diverged")
        self.state.cash[event.asset] += event.amount
        self.state.funding[event.asset] = self.state.funding.get(event.asset, ZERO) + event.amount
        self.state.funding_events[event.event_id] = event
        return True

    def record_corporate_action(self, *, event_id, symbol, quantity_ratio, basis_ratio,
                                cash_flow, evidence) -> bool:
        """Confirm physical equity terms; cash_flow is the signed account cash amount.

        basis_ratio scales total cost basis, matching portfolio corporate actions.
        Share transformations require completed or canceled orders in the old basis.
        The owning controller commits the evidence journal and account together.
        """
        if not event_id or not evidence:
            raise ValueError("official corporate action identity and evidence required")
        if self.state.market not in {Market.ALPACA_US_EQUITY, Market.BINANCE_EQUITY}:
            raise ValueError("corporate actions require an equity account")
        if symbol not in self.state.instruments:
            raise ValueError("unknown instrument")
        decimal_value(quantity_ratio, "corporate share ratio", positive=True)
        decimal_value(basis_ratio, "corporate basis ratio")
        signed_decimal_value(cash_flow, "corporate cash flow")
        terms = dict(kind="paper_corporate_action", account_id=self.state.account_id,
                     id=event_id, symbol=symbol, quantity_ratio=quantity_ratio,
                     basis_ratio=basis_ratio, cash_flow=cash_flow, evidence=evidence)
        if not self.record_metadata(f"paper:corporate:{event_id}", terms):
            return False
        if not self.state.reconciled:
            raise ValueError("corporate action requires a reconciled account")
        if (quantity_ratio != 1 or basis_ratio != 1) and any(
                r.snapshot.intent.instrument_id == symbol and r.snapshot.status not in TERMINAL
                for r in self.state.orders.values()):
            raise ValueError("share transformation requires no active orders in the old basis")
        currency = self.state.instruments[symbol].quote_currency
        self.state.cash[currency] += cash_flow
        position = self.state.positions.get(symbol)
        if position is not None:
            self.state.positions[symbol] = replace(position,
                quantity=position.quantity * quantity_ratio,
                entry_price=position.entry_price * basis_ratio / quantity_ratio,
                mark_price=position.mark_price / quantity_ratio,
                available_quantity=(None if position.available_quantity is None else
                                    position.available_quantity * quantity_ratio))
        quote = self.state.quotes.get(symbol)
        if quote is not None:
            self.state.quotes[symbol] = replace(quote, price=quote.price / quantity_ratio)
        return True

    def _account_fill(self, intent: OrderIntent, quantity: Decimal, price: Decimal, fee: Decimal) -> None:
        symbol = intent.instrument_id
        currency = self.state.instruments[symbol].quote_currency
        old = self.state.positions.get(symbol, Position(symbol, ZERO, ZERO, price, currency))
        signed = quantity if intent.side == Side.BUY else -quantity
        new_quantity = old.quantity + signed
        if self.state.equity_margin is not None:
            from .portfolio_accounting import short_sale_proceeds
            self.state.short_proceeds[symbol] = short_sale_proceeds(
                old.quantity, self.state.short_proceeds.get(symbol, ZERO), signed, price)
        if intent.reduce_only and (old.quantity * signed >= 0 or abs(signed) > abs(old.quantity)):
            raise ValueError("reduce-only fill would increase risk")
        if self.state.market in {Market.BINANCE_EQUITY, Market.ALPACA_US_EQUITY,
                                 Market.BINANCE_SPOT, Market.CHINA_ASHARE}:
            if new_quantity < 0 and (self.state.equity_margin is None or
                    (not self.state.equity_margin.allow_short and new_quantity < min(ZERO, old.quantity))):
                raise ValueError("cash-funded paper inventory does not support short sales")
            self.state.cash[currency] -= signed * price + fee
        else:
            realized = ZERO
            if old.quantity * signed < 0:
                closed = min(abs(old.quantity), abs(signed))
                realized = closed * (price - old.entry_price) * (1 if old.quantity > 0 else -1)
            self.state.cash[currency] += realized - fee
        if not new_quantity:
            self.state.positions.pop(symbol, None)
            return
        if old.quantity * signed >= 0:
            entry = (abs(old.quantity) * old.entry_price + quantity * price) / abs(new_quantity)
        elif old.quantity * new_quantity > 0:
            entry = old.entry_price
        else:
            entry = price
        mark = self.state.quotes[symbol].price
        self.state.positions[symbol] = Position(symbol, new_quantity, entry, mark, currency)

    def submit_order(self, intent: OrderIntent) -> OrderEvent:
        price = self.state.quotes[intent.instrument_id].price
        reservation = max(price, intent.limit_price or price)
        self.state.orders[intent.client_order_id] = OrderRecord(OrderSnapshot(intent), self.clock(), reservation)
        event = self._event(intent.client_order_id, S.SUBMITTED, ZERO, None, ZERO)
        self.apply(event)
        return event

    def fill(self, order_id: str, quantity: Decimal, price: Decimal | None = None) -> OrderEvent | None:
        """Simulate a fill inside the owning controller transaction.

        Optional fill_admission(broker, order, quantity, execution_price) returns
        a nonnegative Decimal not exceeding the candidate or remaining order.
        Zero rejects without an event. Policies must not publish external state;
        confirmed event replay uses apply(), not this simulation admission.
        """
        decimal_value(quantity, "fill quantity", positive=True)
        order = self.state.orders[order_id].snapshot
        if order.status in TERMINAL or order.reconcile_required:
            raise ValueError("order is not executable")
        price = self.state.quotes[order.intent.instrument_id].price if price is None else price
        decimal_value(price, "fill price", positive=True)
        if self.fill_admission is not None:
            admitted = self.fill_admission(self, order, quantity, price)
            decimal_value(admitted, "admitted fill quantity")
            if admitted > min(quantity, order.intent.quantity - order.cumulative_filled_quantity):
                raise ValueError("fill admission cannot increase executable quantity")
            if not admitted:
                return None
            quantity = admitted
        total = order.cumulative_filled_quantity + quantity
        status = S.FILLED if total == order.intent.quantity else S.PARTIALLY_FILLED
        event = self._event(order_id, status, total, price,
                            order.cumulative_fee + quantity * price * self.state.fee_rate)
        self.apply(event)
        return event

    def reject(self, order_id: str) -> OrderEvent:
        order = self.state.orders[order_id].snapshot
        event = self._event(order_id, S.REJECTED, order.cumulative_filled_quantity, None, order.cumulative_fee)
        self.apply(event)
        return event

    def cancel_order(self, client_order_id: str) -> OrderEvent:
        order = self.state.orders[client_order_id].snapshot
        if order.status in TERMINAL:
            return self.query_order(client_order_id)
        if order.reconcile_required:
            raise ValueError("RECONCILE_REQUIRED")
        event = self._event(client_order_id, S.CANCELED, order.cumulative_filled_quantity, None, order.cumulative_fee)
        self.apply(event)
        return event

    def query_order(self, client_order_id: str) -> OrderEvent:
        return self.state.confirmations[client_order_id]

    def mark_unknown(self, order_id: str) -> None:
        self.state.orders[order_id] = unknown(self.state.orders[order_id])
        self.state.reconciled = False

    def _insufficient_collateral(self, account):
        if self.state.equity_margin is not None:
            return account.official_available < ZERO
        return any(asset.available < ZERO for asset in account.assets)

    def restricted_short_proceeds(self):
        """Gross original sale proceeds still restricted by outstanding short shares."""
        return sum(self.state.short_proceeds.values(), ZERO)

    def margin_policy_reason(self, candidate=None, price=None):
        """Project confirmed holdings and non-netted pending opening legs."""
        maintenance_rate = self.equity_maintenance.maintenance_rate
        opening_maintenance_per_share = self.equity_maintenance.opening_maintenance_per_share

        policy = self.state.equity_margin
        account = self.read_account()
        gross = effective = initial = maintenance = buying = ZERO
        longs = {}
        closable = {p.instrument_id: abs(p.quantity) for p in account.positions}

        def add(symbol, quantity, mark, short, pending=False):
            nonlocal gross, effective, initial, maintenance
            instrument = self.state.instruments[symbol]
            nominal = quantity * mark
            gross += nominal
            effective += nominal * instrument.economic_multiplier
            initial += nominal * max(policy.equity_initial_rate(short),
                ZERO if instrument.marginable else Decimal(1))
            requirement = max(instrument.maintenance_requirement or ZERO,
                policy.short_maintenance_rate if short else policy.long_maintenance_rate,
                ZERO if instrument.marginable else Decimal(1))
            maintenance += quantity * (opening_maintenance_per_share(mark, short=short, asset_requirement=requirement * 100)
                if pending else mark * maintenance_rate(mark, short=short, asset_requirement=requirement * 100))
            if not short:
                longs[symbol] = longs.get(symbol, ZERO) + nominal

        for position in account.positions:
            add(position.instrument_id, abs(position.quantity), position.mark_price, position.quantity < ZERO)
        pending = [(r.snapshot.intent, r.snapshot.intent.quantity - r.snapshot.cumulative_filled_quantity,
                    r.reservation_price) for r in self.state.orders.values() if r.snapshot.status not in TERMINAL]
        if candidate is not None:
            pending.append((candidate, candidate.quantity, price))
        for intent, remaining, mark in pending:
            held = self.state.positions.get(intent.instrument_id)
            opposite = held is not None and ((intent.side == Side.BUY) != (held.quantity > ZERO))
            closing = min(remaining, closable[intent.instrument_id]) if opposite else ZERO
            if closing:
                closable[intent.instrument_id] -= closing
            opening = remaining - closing
            short = intent.side == Side.SELL
            if opening:
                add(intent.instrument_id, opening, mark, short, pending=True)
            buying += remaining * mark if not short else opening * mark * policy.equity_initial_rate(True)
        for reason, ceiling in policy.exposure_limits(account.official_equity):
            value = gross if reason == 'GROSS' else effective
            if ceiling is not None and value > ceiling:
                return 'EQUITY_POLICY_' + reason + '_LIMIT'
        for reason, value, ceiling in (
                ('INITIAL_MARGIN', initial, policy.max_initial_margin),
                ('MAINTENANCE_MARGIN', maintenance, policy.max_maintenance_margin),
                ('BUYING_POWER', buying, policy.max_buying_power)):
            if ceiling is not None and value > ceiling:
                return 'EQUITY_POLICY_' + reason + '_LIMIT'
        if policy.max_long_symbol_weight is not None and any(
                value > account.official_equity * policy.max_long_symbol_weight for value in longs.values()):
            return 'EQUITY_POLICY_LONG_SYMBOL_WEIGHT_LIMIT'
        if policy.initial_margin_basis == 'broker_equity' and account.official_equity < Decimal(2000):
            quantities = {p.instrument_id: p.quantity for p in account.positions}
            cash = account.official_cash
            if candidate is not None:
                signed = candidate.quantity if candidate.side == Side.BUY else -candidate.quantity
                quantities[candidate.instrument_id] = quantities.get(candidate.instrument_id, ZERO) + signed
                cash -= signed * price + candidate.quantity * price * self.state.fee_rate
            if cash < ZERO or any(q < ZERO for q in quantities.values()):
                return 'MINIMUM_MARGIN_EQUITY'
            sellable = {symbol: max(ZERO, quantity) for symbol, quantity in quantities.items()}
            for intent, remaining, mark in pending:
                if intent is candidate:
                    continue
                if intent.side == Side.BUY:
                    cash -= remaining * mark * (1 + self.state.fee_rate)
                else:
                    owned = sellable.get(intent.instrument_id, ZERO)
                    if remaining > owned:
                        return 'MINIMUM_MARGIN_EQUITY'
                    sellable[intent.instrument_id] = owned - remaining
            if cash < ZERO:
                return 'MINIMUM_MARGIN_EQUITY'
        return None

    def _margin_account(self, exclude_order_id):
        maintenance_rate = self.equity_maintenance.maintenance_rate
        opening_maintenance_per_share = self.equity_maintenance.opening_maintenance_per_share

        policy = self.state.equity_margin
        positions = tuple(self.state.positions[k] for k in sorted(self.state.positions))
        cash = self.state.cash["USD"]
        equity = cash + sum((p.quantity * p.mark_price for p in positions), ZERO)
        initial = maintenance = reserve = ZERO
        requirements = {}
        for p in positions:
            short = p.quantity < ZERO
            nominal = abs(p.quantity) * p.mark_price
            instrument = self.state.instruments[p.instrument_id]
            initial += nominal * max(policy.equity_initial_rate(short), ZERO if instrument.marginable else Decimal(1))
            reserve += nominal * (policy.short_reserve_rate if short else policy.long_reserve_rate)
            rate = policy.short_maintenance_rate if short else policy.long_maintenance_rate
            rate = max(rate, instrument.maintenance_requirement or ZERO, ZERO if instrument.marginable else Decimal(1))
            requirements[p.instrument_id] = rate
            maintenance += nominal * maintenance_rate(p.mark_price, short=short,
                                                     asset_requirement=rate * 100)
        pending = ZERO
        closable = {p.instrument_id: abs(p.quantity) for p in positions}
        orders = []
        for record in self.state.orders.values():
            order = record.snapshot
            if order.status in TERMINAL or order.intent.client_order_id == exclude_order_id:
                continue
            orders.append(order)
            intent = order.intent
            remaining = intent.quantity - order.cumulative_filled_quantity
            position = self.state.positions.get(intent.instrument_id)
            opposite = position is not None and ((intent.side == Side.BUY) != (position.quantity > ZERO))
            closing = min(remaining, closable[intent.instrument_id]) if opposite else ZERO
            if closing:
                closable[intent.instrument_id] -= closing
            opening = remaining - closing
            short = intent.side == Side.SELL
            instrument = self.state.instruments[intent.instrument_id]
            rate = max(policy.equity_initial_rate(short), ZERO if instrument.marginable else Decimal(1))
            if policy.initial_margin_basis == "broker_equity":
                requirement = max(instrument.maintenance_requirement or ZERO,
                    policy.short_maintenance_rate if short else policy.long_maintenance_rate)
                rate = max(rate, opening_maintenance_per_share(record.reservation_price, short=short, asset_requirement=requirement * 100) / record.reservation_price)
            rate += policy.short_reserve_rate if short else policy.long_reserve_rate
            pending += record.reservation_price * (opening * rate + remaining * self.state.fee_rate)
        available = equity - max(initial, maintenance) - reserve - pending
        buying_power = max(ZERO, available) / policy.long_initial_rate
        return AccountSnapshot(self.state.market, self.state.account_id,
            (AssetBalance("USD", cash, self.restricted_short_proceeds() + reserve + pending),), positions, tuple(orders),
            self.clock(), self.state.reconciled, official_equity=equity, official_cash=cash,
            official_available=available, initial_margin=initial,
            unrealized_pnl=sum((p.quantity * (p.mark_price - p.entry_price) for p in positions), ZERO),
            cumulative_external_cash_flow=ZERO, buying_power=buying_power,
            regt_buying_power=buying_power, non_marginable_buying_power=max(ZERO, available),
            maintenance_margin=maintenance, margin_multiplier=1 / policy.long_initial_rate,
            shorting_enabled=policy.allow_short, maintenance_requirements=requirements,
            initial_requirements={p.instrument_id: (Decimal(".5") if self.state.instruments[p.instrument_id].marginable else Decimal(1)) for p in positions})

    def read_account(self, *, exclude_order_id=None) -> AccountSnapshot:
        """Project collateral; fill admission may release its own pending reservation."""
        if self.state.equity_margin is not None:
            return self._margin_account(exclude_order_id)
        reserved = {currency: ZERO for currency in self.state.cash}
        if self.state.market == Market.BINANCE_USDM:
            for position in self.state.positions.values():
                reserved[position.quote_currency] += abs(position.quantity) * position.entry_price
        closable = {symbol: abs(p.quantity) for symbol, p in self.state.positions.items()}
        for record in self.state.orders.values():
            order = record.snapshot
            if order.status in TERMINAL or order.intent.client_order_id == exclude_order_id:
                continue
            intent = order.intent
            symbol = intent.instrument_id
            currency = self.state.instruments[symbol].quote_currency
            remaining = intent.quantity - order.cumulative_filled_quantity
            position = self.state.positions.get(symbol)
            opposite = position is not None and ((intent.side == Side.BUY) != (position.quantity > 0))
            closing = min(remaining, closable[symbol]) if opposite else ZERO
            if closing:
                closable[symbol] -= closing
            # Owned quantity may collateralize only one outstanding close.
            # Closing fees are funded by released collateral or sale proceeds.
            opening = remaining - closing
            reserved[currency] += opening * record.reservation_price * (1 + self.state.fee_rate)
        return AccountSnapshot(self.state.market, self.state.account_id,
            tuple(AssetBalance(c, total, reserved[c]) for c, total in sorted(self.state.cash.items())),
            tuple(self.state.positions[k] for k in sorted(self.state.positions)),
            tuple(r.snapshot for r in self.state.orders.values() if r.snapshot.status not in TERMINAL
                  and r.snapshot.intent.client_order_id != exclude_order_id),
            self.clock(), self.state.reconciled)

    def is_reduction(self, intent: OrderIntent, *, include_pending: bool = True) -> bool:
        position = self.state.positions.get(intent.instrument_id)
        signed = intent.quantity if intent.side == Side.BUY else -intent.quantity
        if position is None or position.quantity * signed >= 0:
            return False
        pending = ZERO
        if include_pending:
            pending = sum((r.snapshot.intent.quantity - r.snapshot.cumulative_filled_quantity
                for r in self.state.orders.values()
                if r.snapshot.status not in TERMINAL
                and r.snapshot.intent.instrument_id == intent.instrument_id
                and r.snapshot.intent.side == intent.side), ZERO)
        return intent.quantity <= abs(position.quantity) - pending

    def reconcile(self) -> AccountSnapshot:
        """Local paper authority only; never infer an exchange order is absent."""
        for order_id, record in tuple(self.state.orders.items()):
            confirmation = self.query_order(order_id)
            # The paper account projection and this confirmation commit together.
            # A query confirms status without replaying its already booked fill.
            self.state.orders[order_id] = replace(record, snapshot=replace(
                record.snapshot, status=confirmation.status, reconcile_required=False))
        self.state.reconciled = True
        account = self.read_account()
        if self.state.equity_margin is None and self._insufficient_collateral(account):
            self.state.reconciled = False
            return self.read_account()
        return account
