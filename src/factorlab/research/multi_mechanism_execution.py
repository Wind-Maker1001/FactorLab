"""Offline target-weight execution through the existing USD-M paper account.

Bar timestamps identify opens; weights at a timestamp are close signals and execute
at the following open (plus delay_bars). All symbols require the same UTC grid.
Rules map symbols to stepSize, minQty, minNotional and tickSize. Orders are
single-bar attempts: partial remainders are canceled, not silently carried forward.
Every supplied signal row requests a rebalance. Final close liquidation pays normal
friction and shares the final bar's volume allowance; residual inventory is reported.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_DOWN, ROUND_UP

import numpy as np
import pandas as pd

from factorlab.trading.contracts import FundingEvent, Market, OrderIntent, OrderType, Side
from factorlab.trading.paper import Instrument, PaperBroker, Quote


def _d(value):
    return Decimal(str(value))


def _frame(frame):
    frame = frame.copy()
    frame.index = pd.to_datetime(frame.pop("date") if "date" in frame else frame.index, utc=True)
    if not frame.index.is_unique or not frame.index.is_monotonic_increasing:
        raise ValueError("timestamps must be unique and increasing")
    return frame


class _PrefundedWallets:
    """Dispatch the existing replay lifecycle to independently funded paper wallets."""

    def __init__(self, symbols, spot_symbols, capital, spot_capital, fee_rate):
        self.spot_symbols = spot_symbols
        self.spot = PaperBroker(Market.BINANCE_SPOT, 'offline-spot',
            tuple(Instrument(s, 'USDT') for s in symbols if s in spot_symbols),
            {'USDT': _d(spot_capital)}, fee_rate=_d(fee_rate))
        self.perp = PaperBroker(Market.BINANCE_USDM, 'offline-perp',
            tuple(Instrument(s, 'USDT') for s in symbols if s not in spot_symbols),
            {'USDT': _d(capital) - _d(spot_capital)}, fee_rate=_d(fee_rate))
        self.initial_capital = {self.spot.state.account_id: _d(spot_capital),
                                self.perp.state.account_id: _d(capital) - _d(spot_capital)}
        self.state = self
        self.order_wallet = {}

    @property
    def positions(self):
        return self.spot.state.positions | self.perp.state.positions

    @property
    def cash(self):
        return {'USDT': self.spot.state.cash['USDT'] + self.perp.state.cash['USDT']}

    @property
    def funding(self):
        return self.perp.state.funding

    @property
    def clock(self):
        return self.perp.clock

    @clock.setter
    def clock(self, value):
        self.spot.clock = self.perp.clock = value

    @property
    def record_event(self):
        return self.perp.record_event

    @record_event.setter
    def record_event(self, value):
        self.spot.record_event = self.perp.record_event = value

    def wallet(self, symbol):
        return self.spot if symbol in self.spot_symbols else self.perp

    def set_quote(self, quote):
        self.wallet(quote.instrument_id).set_quote(quote)

    def read_account(self):
        from dataclasses import replace
        from factorlab.trading.contracts import AssetBalance

        spot, perp = self.spot.read_account(), self.perp.read_account()
        return replace(perp, assets=(AssetBalance('USDT', self.cash['USDT'],
            spot.assets[0].reserved + perp.assets[0].reserved),),
            positions=spot.positions + perp.positions)

    def equity(self):
        return self.cash['USDT'] + sum((p.quantity * p.mark_price
            for p in self.spot.state.positions.values()), Decimal(0)) + sum(
            (p.quantity * (p.mark_price - p.entry_price)
             for p in self.perp.state.positions.values()), Decimal(0))

    def submit_order(self, intent):
        wallet = self.wallet(intent.instrument_id)
        self.order_wallet[intent.client_order_id] = wallet
        return wallet.submit_order(intent)

    def fill(self, identity, quantity, price):
        return self.order_wallet[identity].fill(identity, quantity, price)

    def cancel_order(self, identity):
        return self.order_wallet[identity].cancel_order(identity)

    def apply_funding(self, event):
        return self.perp.apply_funding(event)


def replay(bars, weights, funding, rules, start, end, capital=10000,
           fee_rate=.0005, slippage_bps=3, participation=.01, fill_ratio=1., delay_bars=0,
           lifecycle=None, observer=None, allow_short=False, reserve_policy=None,
           allow_missing=False, capture_details=None, adverse_hourly_rate_shift=0.,
           output_level=None, liquidate_terminal=True, spot_symbols=(), spot_capital=None,
           funding_economics='regular_only'):
    """Return daily marks, fills, audit events, metrics and explicit residuals.

    daily columns: equity, cash, gross, fees, funding, return. Fees/funding are
    cumulative USDT amounts (funding signed). fills contain actual broker fills;
    audit includes submissions, cancellations, funding and skipped attempts.
    Gross is marked position notional/equity. Purchases are bounded by both
    marked unlevered exposure and PaperBroker's entry-notional collateral API.
    Funding uses only supplied realized events, before any same-time order.
    liquidate_terminal=False marks open inventory at the observation cutoff;
    extending an observation replays from the same initial account and inputs.
    """
    if funding_economics not in ('regular_only', 'linear_scenario'):
        raise ValueError('unknown funding economics')
    if output_level not in (None, 'summary', 'standard', 'full'):
        raise ValueError('output_level must be summary, standard or full')
    if output_level is not None and capture_details is not None:
        raise ValueError('choose output_level or legacy capture_details, not both')
    legacy = output_level is None
    capture_details = (True if capture_details is None else capture_details) if legacy else output_level == 'full'
    retain_audit = legacy or output_level == 'full'
    retain_fills = output_level != 'summary'
    retain_daily = output_level != 'summary'
    if capital <= 0 or not 0 <= fee_rate < 1 or slippage_bps < 0:
        raise ValueError("invalid capital or friction")
    if not 0 <= participation <= 1 or not 0 <= fill_ratio <= 1:
        raise ValueError("participation and fill_ratio must lie in [0, 1]")
    if not isinstance(delay_bars, int) or delay_bars < 0:
        raise ValueError("delay_bars must be a nonnegative integer")
    if lifecycle not in (None, "BH-A", "BH-B"):
        raise ValueError("unknown lifecycle")
    spot_symbols = frozenset(spot_symbols)
    dual_wallet = bool(spot_symbols)
    if dual_wallet and (not allow_short or lifecycle
                        or spot_capital is None or not 0 < spot_capital < capital):
        raise ValueError("spot wallets require signed execution and explicit prefunding")
    symbols = sorted(bars)
    if not spot_symbols.issubset(symbols):
        raise ValueError("unknown spot symbols")
    frames = {s: _frame(bars[s]) for s in symbols}
    grid = frames[symbols[0]].index
    if any(not f.index.equals(grid) for f in frames.values()):
        raise ValueError("bars must share one timestamp grid")
    if allow_missing and not allow_short:
        raise ValueError("missing-grid research requires the signed lifecycle path")
    arrays, available_bars = {}, {}
    for s, f in frames.items():
        a = f[["open", "high", "low", "close", "volume"]].to_numpy(dtype=float)
        available = np.isfinite(a).all(axis=1)
        absent = np.isnan(a).all(axis=1)
        if ((not allow_missing and not available.all())
                or (allow_missing and not (available | absent).all())
                or (a[available, :4] <= 0).any() or (a[available, 4] < 0).any()):
            raise ValueError("invalid OHLCV")
        arrays[s], available_bars[s] = a, available
    w = _frame(weights).reindex(columns=symbols, fill_value=0)
    if (not np.isfinite(w.to_numpy()).all() or (not allow_short and (w < 0).any().any())
            or (w.abs().sum(axis=1) > 1 + 1e-12).any()):
        raise ValueError("weights must be finite, gross <= 1 and long-only unless allow_short")
    if any((w[s] < 0).any() for s in spot_symbols):
        raise ValueError("cash-funded spot cannot be short")
    if any(not funding[s].empty for s in spot_symbols.intersection(funding)):
        raise ValueError("spot cannot receive perpetual funding")
    if allow_short and lifecycle is not None:
        raise ValueError("BH lifecycle contracts require long-only holdings")
    if reserve_policy is not None:
        if not allow_short or not 0 <= reserve_policy['trigger'] < reserve_policy['restore'] < 1:
            raise ValueError("signed reserve policy requires 0 <= trigger < restore < 1")
    start, end = pd.to_datetime(start, utc=True), pd.to_datetime(end, utc=True)
    indices = np.flatnonzero((grid >= start) & (grid <= end))
    if not len(indices):
        raise ValueError("empty replay interval")
    schedule = {}
    # Each supplied row is an explicit rebalance decision, including retries
    # after partial fills. Warmup targets do not silently initialize inventory.
    for timestamp, row in w.iterrows():
        i = grid.searchsorted(timestamp, side="right") + delay_bars
        if i < len(grid) and start <= grid[i] <= end:
            schedule[i] = row.to_numpy(dtype=float)
    prior = w.loc[w.index < start]
    if len(prior):
        first = indices[0] + delay_bars
        if first <= indices[-1]:
            schedule.setdefault(first, prior.iloc[-1].to_numpy(dtype=float))
    bar_duration = grid[1] - grid[0]
    terminal_time = grid[indices[-1]] + bar_duration if lifecycle or allow_short else grid[indices[-1]]
    events = []
    for s, f in funding.items():
        if s in spot_symbols:
            continue
        from .cross_sectional_data import funding_events
        previous = None
        for row in funding_events(f).to_dict("records"):
            timestamp = pd.to_datetime(row["timestamp"], utc=True)
            if start <= timestamp <= terminal_time:
                hours = _d((timestamp-previous).total_seconds()/3600) if previous is not None else None
                adverse_rate = (hours*_d(adverse_hourly_rate_shift) if hours is not None
                                else None if adverse_hourly_rate_shift else Decimal(0))
                mark = _d(row['mark'])
                if not mark.is_finite() or mark <= 0:
                    raise ValueError('funding requires finite positive event mark')
                source_type = None if pd.isna(row['rate_type']) else str(row['rate_type'])
                if source_type == 'Special' and funding_economics != 'linear_scenario':
                    # TODO: bind historical vendor Special applicability before actual-fee replay.
                    raise ValueError('Special funding requires explicit linear_scenario economics')
                events.append((timestamp, s, _d(row["rate"]), mark, adverse_rate, source_type))
            previous = timestamp
    events.sort(key=lambda item: (item[0], item[1]))
    now = start.to_pydatetime()
    broker = PaperBroker(Market.BINANCE_USDM, "offline-replay",
                         tuple(Instrument(s, "USDT") for s in symbols),
                         {"USDT": _d(capital)}, fee_rate=_d(fee_rate))
    if dual_wallet:
        broker = _PrefundedWallets(symbols, spot_symbols, capital, spot_capital, fee_rate)
    audit, fills, daily = [], [], []
    orders = [] if retain_fills and not legacy else None
    fill_count = audit_count = rejected_count = 0
    slippage = turnover = 0.
    daily_values = (np.empty((len(grid[indices].normalize().unique()), 3), dtype=float)
                    if not retain_daily else None)
    daily_times = []
    daily_count = 0
    peak_nav, maximum_drawdown = float(capital), 0.
    execution_constraints = []
    broker.clock = lambda: now
    def record(event):
        nonlocal audit_count
        audit_count += 1
        if retain_audit:
            audit.append(event)
        return True
    broker.record_event = record
    rule = {s: {k: _d(rules[s][k]) for k in
                ("stepSize", "minQty", "minNotional", "tickSize")} for s in symbols}
    if any(r["stepSize"] <= 0 or r["tickSize"] <= 0 or r["minQty"] < 0 or r["minNotional"] < 0 for r in rule.values()):
        raise ValueError("invalid exchange rules")
    fees = Decimal(0)
    max_demand = 0.
    symbol_fees = {s: 0. for s in symbols}
    symbol_pnl = {s: Decimal(0) for s in symbols}
    event_index = 0
    snapshots = []
    termination = None
    default_time = None
    exiting = False
    reducing = False
    def snapshot(phase, **details):
        nonlocal default_time
        if phase == 'default':
            timestamp = pd.Timestamp(now)
            default_time = timestamp if default_time is None else min(default_time, timestamp)
        if not legacy and output_level != 'full' and observer is None and phase not in (
                'before_open_policy', 'before_reserve_policy', 'terminal'):
            if output_level == 'standard' and phase in ('default', 'trigger', 'failed_submit_postmutation', 'failed_fill_postmutation'):
                snapshots.append(dict(timestamp=now, phase=phase, **details))
            return None
        if not capture_details and observer is None and phase not in (
                'before_open_policy', 'before_reserve_policy', 'default', 'terminal'):
            return None
        if not lifecycle and not allow_short and observer is None and phase != "terminal":
            return None
        account = broker.read_account().assets[0]
        collateral = sum((abs(p.quantity)*p.entry_price for s, p in broker.state.positions.items() if s not in spot_symbols), Decimal(0))
        unrealized = sum((p.quantity*(p.mark_price-p.entry_price) for p in broker.state.positions.values()), Decimal(0))
        gross = sum((abs(p.quantity)*p.mark_price for p in broker.state.positions.values()), Decimal(0))
        row = dict(timestamp=now, phase=phase, cash=float(broker.state.cash["USDT"]),
            entry_collateral=float(collateral), available=float(account.available),
            pending=float(broker.state.cash["USDT"]-collateral-account.available),
            unrealized=float(unrealized), equity=float(broker.equity() if dual_wallet else broker.state.cash["USDT"]+unrealized),
            gross=float(gross), net_notional=float(sum((p.quantity*p.mark_price for p in broker.state.positions.values()), Decimal(0))),
            long_notional=float(sum((p.quantity*p.mark_price for p in broker.state.positions.values() if p.quantity > 0), Decimal(0))),
            short_notional=float(sum((-p.quantity*p.mark_price for p in broker.state.positions.values() if p.quantity < 0), Decimal(0))),
            marked_notional=float(gross), reserved_utilization=float((collateral+broker.state.cash["USDT"]-collateral-account.available)/broker.state.cash["USDT"]) if broker.state.cash["USDT"] else None, fees=float(fees), funding=float(broker.state.funding.get("USDT", 0)), **details)
        if dual_wallet:
            row['wallets'] = {}
            for name, wallet in (('spot', broker.spot), ('perpetual', broker.perp)):
                spot = wallet is broker.spot
                wallet_cash = wallet.state.cash['USDT']
                wallet_collateral = (Decimal(0) if spot else sum(
                    (abs(p.quantity)*p.entry_price for p in wallet.state.positions.values()), Decimal(0)))
                wallet_unrealized = sum((p.quantity*(p.mark_price-p.entry_price)
                    for p in wallet.state.positions.values()), Decimal(0))
                wallet_inventory = sum((p.quantity*p.mark_price
                    for p in wallet.state.positions.values()), Decimal(0)) if spot else Decimal(0)
                row['wallets'][name] = dict(
                    initial_capital=float(broker.initial_capital[wallet.state.account_id]),
                    cash=float(wallet_cash), entry_collateral=float(wallet_collateral),
                    available=float(wallet.read_account().assets[0].available),
                    equity=float(wallet_cash + (wallet_inventory if spot else wallet_unrealized)),
                    unrealized=float(wallet_unrealized), inventory_value=float(wallet_inventory))
            row['unrealized'] = row['wallets']['perpetual']['unrealized']
            row['spot_inventory_value'] = row['wallets']['spot']['inventory_value']
        if (legacy or output_level == 'full') and (lifecycle or allow_short or observer):
            snapshots.append(row)
        elif output_level == 'standard' and phase in ('default', 'trigger', 'failed_submit_postmutation', 'failed_fill_postmutation'):
            snapshots.append(dict(timestamp=now, phase=phase, **details))
        if observer:
            observer(row)
        return row
    def equity():
        if dual_wallet:
            return broker.equity()
        return broker.state.cash["USDT"] + sum(
            (p.quantity * (p.mark_price - p.entry_price) for p in broker.state.positions.values()), Decimal(0))
    def execute(s, quantity, side, reference, allowance, reason):
        nonlocal fees, termination, fill_count, rejected_count, audit_count, slippage, turnover
        r = rule[s]
        wallet = broker.wallet(s) if dual_wallet else broker
        price = reference * (1 + _d(slippage_bps) / 10000 * (1 if side == Side.BUY else -1))
        price = (price / r["tickSize"]).to_integral_value(rounding=ROUND_UP if side == Side.BUY else ROUND_DOWN) * r["tickSize"]
        requested = quantity
        old_position = broker.state.positions.get(s)
        signed = 1 if side == Side.BUY else -1
        reduction = old_position is not None and old_position.quantity * signed < 0
        if reduction:
            quantity = min(quantity, abs(old_position.quantity))
        if (allow_short and not reduction) or (not allow_short and side == Side.BUY):
            available = wallet.read_account().assets[0].available
            if reserve_policy is not None:
                reserve_capital = broker.initial_capital[wallet.state.account_id] if dual_wallet else _d(capital)
                available -= _d(reserve_policy['restore']) * reserve_capital
            gross = sum((abs(p.quantity) * p.mark_price for p in broker.state.positions.values()), Decimal(0))
            quantity = min(quantity, max(Decimal(0), available) / (price * (1 + _d(fee_rate))),
                           max(Decimal(0), equity() - gross) / (price * (1 + _d(fee_rate))))
        budget_quantity = quantity
        quantity = (quantity / r["stepSize"]).to_integral_value(rounding=ROUND_DOWN) * r["stepSize"]
        actual = (min(quantity, allowance) / r["stepSize"]).to_integral_value(rounding=ROUND_DOWN) * r["stepSize"]
        if capture_details and (actual < requested or actual < r["minQty"] or actual * price < r["minNotional"]):
            causes = []
            if budget_quantity < requested:
                causes.append("opening_capital_or_gross_limit" if not reduction else "reduce_only_position_limit")
            if quantity < budget_quantity or actual < min(quantity, allowance):
                causes.append("quantity_precision")
            if allowance < quantity:
                causes.append("participation_or_partial_fill")
            if actual < r["minQty"]:
                causes.append("minimum_quantity")
            if actual * price < r["minNotional"]:
                causes.append("minimum_notional")
            execution_constraints.append(dict(timestamp=now, symbol=s, reason="execution_constraints",
                order_reason=reason, side=side.value, requested=requested,
                admitted=actual, allowance=allowance, causes=causes))
        if actual < r["minQty"] or actual * price < r["minNotional"] or actual == 0:
            rejected_count += 1
            audit_count += 1
            if retain_audit:
                audit.append({"timestamp": now, "symbol": s, "reason": reason, "requested": requested, "unfilled": requested})
            return Decimal(0)
        identity = f"replay-{fill_count}-{audit_count}"
        intent = OrderIntent(wallet.state.market, s, side, OrderType.MARKET,
                             quantity, None, identity, reduce_only=reduction)
        realized = (actual * (price-old_position.entry_price)
                    * (1 if old_position.quantity > 0 else -1)) if reduction else Decimal(0)
        if allow_short:
            available = wallet.read_account().assets[0].available
            released = (actual * price if s in spot_symbols else actual * old_position.entry_price) if reduction else -actual * price
            cash_realized = Decimal(0) if s in spot_symbols else realized
            if available < 0 or available + released + cash_realized - actual*price*_d(fee_rate) < 0:
                rejected_count += 1
                termination = "default_with_liability"
                snapshot("default", symbol=s, reason="signed_collateral_admission")
                return Decimal(0)
        snapshot("before_submit", symbol=s, side=side.value, reason=reason)
        if lifecycle and side == Side.SELL:
            available = broker.read_account().assets[0].available
            # Submission itself is checked before any collateral release by fill.
            # Reduction releases entry collateral and realizes PnL: net release=q*price-fee.
            post_available = available + actual*price*(1-_d(fee_rate))
            if available < 0 or post_available < 0:
                rejected_count += 1
                termination = "default_with_liability"
                snapshot("default", symbol=s, reason="reduce_only_admission")
                return Decimal(0)
        try:
            broker.submit_order(intent)
            if orders is not None:
                orders.append(intent)
        except (ValueError, ArithmeticError):
            snapshot("failed_submit_postmutation", symbol=s)
            raise
        snapshot("after_submit", symbol=s)
        snapshot("before_fill", symbol=s, quantity=float(actual), price=float(price))
        try:
            event = broker.fill(identity, actual, price)
        except (ValueError, ArithmeticError):
            snapshot("failed_fill_postmutation", symbol=s)
            raise
        symbol_pnl[s] += realized-event.cumulative_fee
        if actual < quantity:
            broker.cancel_order(identity)
        fees += event.cumulative_fee
        symbol_fees[s] += float(event.cumulative_fee)
        fill_count += 1
        slippage += float(actual*abs(price-reference))
        turnover += float(actual*price) / capital
        if retain_fills:
            fills.append({"timestamp": now, "symbol": s, "side": side.value,
                          "quantity": float(actual), "price": float(price),
                          "reference_price": float(reference), "slippage_usdt": float(actual*abs(price-reference)),
                          "fee": float(event.cumulative_fee), "reason": reason,
                          "unfilled": float(requested - actual)})
        snapshot("after_fill", symbol=s, side=side.value, quantity=float(actual),
                 reference=float(reference), price=float(price), slippage_usdt=float(actual*abs(price-reference)), reason=reason)
        return actual
    def settle_until(boundary, inclusive=True):
        nonlocal now, event_index, termination
        while event_index < len(events) and (events[event_index][0] <= boundary if inclusive else events[event_index][0] < boundary):
            t, s, rate, mark, adverse_rate, source_type = events[event_index]
            now = t.to_pydatetime()
            if lifecycle or allow_short:
                broker.set_quote(Quote(s, mark, now))
            position = broker.state.positions.get(s)
            quantity = position.quantity if position else Decimal(0)
            if quantity and adverse_rate is None:
                raise ValueError(f'adverse funding requires preceding settlement for held asset: {s} {t}')
            amount = (-quantity * mark * rate - abs(quantity) * mark * adverse_rate
                      if quantity else Decimal(0))
            identity = f'{s}:{t.isoformat()}:{source_type if source_type is not None else "UNTYPED"}'
            symbol_pnl[s] += amount
            snapshot("before_funding", symbol=s, amount=float(amount))
            broker.apply_funding(FundingEvent(broker.wallet(s).state.account_id if dual_wallet else "offline-replay", identity, s, "USDT", "FUNDING_FEE",
                                      amount, now, "offline", f"funding:{identity}"))
            snapshot("funding", symbol=s, amount=float(amount), rate_type=source_type,
                     event_identity=identity, rate=float(rate), mark=float(mark),
                     economics='PER_EVENT_LINEAR_SCENARIO_NOT_VENDOR_CHARGE_PROOF')
            if (lifecycle or allow_short) and (broker.wallet(s) if dual_wallet else broker).read_account().assets[0].available < 0:
                termination = "default_with_liability"
                snapshot("default", reason="negative_available_after_settlement")
            event_index += 1
    for i in indices:
        timestamp = grid[i]
        settle_until(timestamp)
        now = timestamp.to_pydatetime()
        # Decimal account work occurs only on scheduled execution/funding days.
        if lifecycle or allow_short or observer or i in schedule or i == indices[-1]:
            allowance = {s: _d(arrays[s][i-1, 4] if i and available_bars[s][i-1] else 0) * _d(participation) * _d(fill_ratio) for s in symbols}
            for s in symbols:
                if available_bars[s][i]:
                    broker.set_quote(Quote(s, _d(arrays[s][i, 0]), now))
                elif s in broker.state.positions:
                    raise ValueError(f"held asset lacks an observed execution/valuation bar: {s} {timestamp}")
        if lifecycle:
            state = snapshot("before_open_policy")
            if not termination and broker.state.positions:
                breach = state["available"] < 0
                trigger = (state["available"] <= .1*capital or state["gross"] > state["equity"])
                reducing = reducing or (lifecycle == "BH-B" and trigger)
                if reducing and state["available"] >= .2*capital and state["gross"] <= state["equity"]:
                    reducing = False
                if breach:
                    termination = "default_with_liability"
                    snapshot("default", reason="negative_available_after_settlement")
                elif (lifecycle == "BH-A" and state["available"] <= 0) or (lifecycle == "BH-B" and trigger):
                    exiting = lifecycle == "BH-A"
                    snapshot("trigger", reason="collateral_termination" if exiting else "buffer_reduction")
                if exiting or reducing:
                    for s in symbols:
                        position = broker.state.positions.get(s)
                        if position is None:
                            continue
                        available = broker.read_account().assets[0].available
                        gross = sum((p.quantity*p.mark_price for p in broker.state.positions.values()), Decimal(0))
                        price = _d(arrays[s][i, 0])
                        needed = max(Decimal(0), _d(.2*capital)-available, gross-equity())
                        quantity = position.quantity if exiting else min(position.quantity, needed/(price*(1-_d(fee_rate))))
                        # Round upward so the paid reduction reaches its declared buffer.
                        quantity = min(position.quantity, (quantity/rule[s]["stepSize"]).to_integral_value(rounding=ROUND_UP)*rule[s]["stepSize"])
                        allowance[s] -= execute(s, quantity, Side.SELL, price, allowance[s], "collateral_exit" if exiting else "buffer_reduction")
        reserve_action = False
        if allow_short and not termination:
            if equity() <= 0:
                termination = "default_with_liability"
                snapshot("default", reason="nonpositive_equity")
            elif reserve_policy is not None and broker.state.positions:
                state = snapshot("before_reserve_policy")
                if dual_wallet:
                    reducing = reducing or any(
                        wallet.read_account().assets[0].available <=
                        _d(reserve_policy['trigger']) * broker.initial_capital[wallet.state.account_id]
                        for wallet in (broker.spot, broker.perp)) or state['gross'] > state['equity']
                else:
                    reducing = reducing or (state['available'] <= reserve_policy['trigger']*capital
                                            or state['gross'] > state['equity'])
                if reducing:
                    reserve_action = dual_wallet
                    if dual_wallet:
                        fractions = [Decimal(0)]
                        for wallet in (broker.spot, broker.perp):
                            desired = _d(reserve_policy['restore']) * broker.initial_capital[wallet.state.account_id]
                            deficit = desired - wallet.read_account().assets[0].available
                            release = Decimal(0)
                            for s, p in wallet.state.positions.items():
                                side = Side.SELL if p.quantity > 0 else Side.BUY
                                price = _d(arrays[s][i, 0]) * (1 + _d(slippage_bps)/10000 *
                                    (1 if side == Side.BUY else -1))
                                price = (price/rule[s]['tickSize']).to_integral_value(
                                    rounding=ROUND_UP if side == Side.BUY else ROUND_DOWN)*rule[s]['tickSize']
                                release += (abs(p.quantity)*price*(1-_d(fee_rate))
                                    if wallet is broker.spot else abs(p.quantity)*p.entry_price
                                    + p.quantity*(price-p.entry_price) - abs(p.quantity)*price*_d(fee_rate))
                            if deficit > 0:
                                fractions.append(deficit/release if release > 0 else Decimal(1))
                        fractions.append(1-equity()/_d(state['gross']) if state['gross'] else Decimal(0))
                        fraction = min(Decimal(1), max(fractions))
                    else:
                        desired = _d(reserve_policy['restore']) * _d(capital)
                        release = sum((abs(p.quantity)*p.entry_price
                            + p.quantity*(p.mark_price-p.entry_price)
                            - abs(p.quantity)*p.mark_price*_d(fee_rate)
                            for p in broker.state.positions.values()), Decimal(0))
                        fraction = min(Decimal(1), max(Decimal(0),
                            (desired-_d(state['available']))/release if release > 0 else Decimal(1),
                            1-equity()/_d(state['gross']) if state['gross'] else Decimal(0)))
                    snapshot("trigger", reason="linked_wallet_buffer_reduction" if dual_wallet else "signed_buffer_reduction", fraction=float(fraction))
                    for s in symbols:
                        position = broker.state.positions.get(s)
                        if position is None or termination:
                            continue
                        quantity = min(abs(position.quantity),
                            (abs(position.quantity)*fraction/rule[s]['stepSize']).to_integral_value(
                                rounding=ROUND_UP)*rule[s]['stepSize'])
                        if quantity:
                            allowance[s] -= execute(s, quantity,
                                Side.SELL if position.quantity > 0 else Side.BUY,
                                _d(arrays[s][i, 0]), allowance[s], "buffer_reduction")
                    if dual_wallet:
                        reducing = any(wallet.read_account().assets[0].available <
                            _d(reserve_policy['restore'])*broker.initial_capital[wallet.state.account_id]
                            for wallet in (broker.spot, broker.perp)) or sum(
                            (abs(p.quantity)*p.mark_price for p in broker.state.positions.values()), Decimal(0)) > equity()
                    else:
                        reducing = (broker.read_account().assets[0].available < desired
                            or sum((abs(p.quantity)*p.mark_price for p in broker.state.positions.values()), Decimal(0)) > equity())
        if i in schedule and not termination and not exiting and not reserve_action and not (dual_wallet and reducing):
            budget = equity()
            targets = {}
            for s, weight in zip(symbols, schedule[i]):
                if not available_bars[s][i]:
                    if weight:
                        raise ValueError(f"target requires an unobserved execution bar: {s} {timestamp}")
                    targets[s] = Decimal(0)
                else:
                    targets[s] = budget * _d(weight) / _d(arrays[s][i, 0])
            if allow_short:
                # Close/reduce both sides before opening either side. A partial
                # close must finish before the same symbol may reverse direction.
                for phase in ("reduce", "open"):
                    for s in symbols:
                        held = broker.state.positions[s].quantity if s in broker.state.positions else Decimal(0)
                        target = targets[s]
                        if phase == "reduce":
                            quantity = (abs(held) if held*target <= 0 else max(Decimal(0), abs(held)-abs(target)))
                            side = Side.SELL if held > 0 else Side.BUY
                        else:
                            if held*target < 0:
                                continue
                            quantity = max(Decimal(0), abs(target)-abs(held))
                            side = Side.BUY if target > 0 else Side.SELL
                        if quantity > 0 and not termination:
                            prior_volume = arrays[s][i-1, 4] if i else 0
                            max_demand = max(max_demand, float(quantity) / prior_volume if prior_volume else float('inf'))
                            allowance[s] -= execute(s, quantity, side, _d(arrays[s][i, 0]), allowance[s], "target")
            else:
                for side in (Side.SELL, Side.BUY):
                    for s in symbols:
                        held = broker.state.positions[s].quantity if s in broker.state.positions else Decimal(0)
                        delta = targets[s] - held
                        if (delta < 0 and side == Side.SELL) or (delta > 0 and side == Side.BUY):
                            prior_volume = arrays[s][i-1, 4] if i else 0
                            max_demand = max(max_demand, float(abs(delta)) / prior_volume if prior_volume else float('inf'))
                            allowance[s] -= execute(s, abs(delta), side, _d(arrays[s][i, 0]), allowance[s], "target")
        if observer or lifecycle or allow_short:
            snapshot("open")
        # Daily reporting uses floats; no per-bar broker snapshots or Decimal marks.
        is_last = i == indices[-1]
        if lifecycle or allow_short:
            close_time = timestamp + bar_duration
            settle_until(close_time, inclusive=is_last)
        if is_last:
            if lifecycle or allow_short:
                now = terminal_time.to_pydatetime()
            for s in symbols:
                if available_bars[s][i]:
                    broker.set_quote(Quote(s, _d(arrays[s][i, 3]), now))
            if liquidate_terminal:
                for s in symbols:
                    if s in broker.state.positions and termination != "default_with_liability":
                        position = broker.state.positions[s]
                        execute(s, abs(position.quantity), Side.SELL if position.quantity > 0 else Side.BUY,
                                _d(arrays[s][i, 3]), allowance[s], "final_liquidation")
        if is_last or grid[i+1].date() != timestamp.date():
            cash = float(broker.state.cash["USDT"])
            gross = sum(abs(float(p.quantity)) * arrays[s][i, 3] for s, p in broker.state.positions.items())
            net = sum(float(p.quantity) * arrays[s][i, 3] for s, p in broker.state.positions.items())
            nav = cash + sum(float(p.quantity) * (arrays[s][i, 3] - (0 if s in spot_symbols else float(p.entry_price))) for s, p in broker.state.positions.items())
            peak_nav = max(peak_nav, nav)
            maximum_drawdown = max(maximum_drawdown, 1 - nav/peak_nav)
            if retain_daily:
                daily.append({"timestamp": timestamp, "equity": nav, "cash": cash,
                              "gross": gross / nav if nav else np.nan, "net": net / nav if nav else np.nan,
                              "fees": float(fees),
                              "funding": float(broker.state.funding.get("USDT", 0))})
            else:
                daily_values[daily_count] = nav, gross / nav if nav else np.nan, net / nav if nav else np.nan
                daily_times.append(timestamp)
                daily_count += 1
    if retain_daily:
        daily = pd.DataFrame(daily).set_index("timestamp")
    else:
        daily = pd.DataFrame(daily_values[:daily_count],
            index=pd.DatetimeIndex(daily_times, name='timestamp'), columns=['equity', 'gross', 'net'])
    daily["return"] = daily.equity.pct_change()
    daily.iloc[0, daily.columns.get_loc("return")] = daily.equity.iloc[0] / capital - 1
    if lifecycle or allow_short:
        daily.loc[daily.equity.shift(1).le(0), "return"] = np.nan
        daily["investable_return"] = daily.equity.gt(0) & daily.equity.shift(1, fill_value=capital).gt(0)
        daily["valuation_only"] = False
        if default_time is not None:
            boundaries = daily.index + bar_duration
            default_included = (boundaries > default_time) | ((boundaries == default_time) & (boundaries == terminal_time))
            daily.loc[default_included, "investable_return"] = False
            daily.loc[default_included, "valuation_only"] = True
        daily["valuation_return"] = daily["return"]
        daily.loc[~daily.investable_return, "return"] = np.nan
    residuals = {s: float(p.quantity) for s, p in broker.state.positions.items()}
    capacity = capital * participation / max_demand if max_demand > 0 and np.isfinite(max_demand) else None
    terminal = snapshot("terminal", termination=termination or ("paid_orderly_exit" if not residuals else "residual_inventory"),
        account_status="terminated_residual_obligation_valuation_only" if termination == "default_with_liability" else "active_or_paid_exit",
        default_timestamp=str(default_time) if (lifecycle or allow_short) and default_time is not None else None)
    result = {"snapshots": snapshots, "terminal": terminal, "daily": daily, "fills": pd.DataFrame(fills, columns=["timestamp", "symbol", "side", "quantity", "price", "reference_price", "slippage_usdt", "fee", "reason", "unfilled"]), "audit": audit, "execution_constraints": execution_constraints,
            "capacity_usdt": capacity, "max_participation": max_demand if np.isfinite(max_demand) else None,
            "symbol_fees": symbol_fees,
            "attribution": {s: float(symbol_pnl[s] + (broker.state.positions[s].quantity *
                (_d(arrays[s][indices[-1],3])-broker.state.positions[s].entry_price)
                if s in broker.state.positions else Decimal(0))) for s in symbols},
            "residuals": residuals, "metrics": {"total_return": daily.equity.iloc[-1] / capital - 1,
            "fees": float(fees), "funding": float(broker.state.funding.get("USDT", 0)),
            "fully_liquidated": not residuals,
            "funding_economics": funding_economics,
            "funding_source_types": sorted({event[5] or 'UNTYPED' for event in events})}}
    if not legacy:
        from factorlab.metrics.risk import performance

        eligible = daily['return'].dropna().to_numpy(dtype=float)
        risk = performance(eligible) if len(eligible) else {'status': 'NO_INVESTABLE_RETURNS', 'days': 0}
        risk = {key: None if isinstance(value, (float, np.floating)) and not np.isfinite(value) else value
                for key, value in risk.items()}
        result['summary'] = dict(final_nav=float(daily.equity.iloc[-1]), maximum_drawdown=maximum_drawdown,
            trades=fill_count, rejected_orders=rejected_count, audit_events=audit_count,
            slippage=slippage, turnover=turnover,
            max_gross=float(daily.gross.max()), mean_net=float(daily.net.mean()),
            mean_gross=float(daily.gross.mean()), risk=risk,
            observations=len(daily), investable_observations=len(eligible),
            status='DEFAULT' if termination == 'default_with_liability' else 'COMPLETE',
            net_return=result['metrics']['total_return'], fees=float(fees),
            funding=result['metrics']['funding'])
        result['output_policy'] = dict(schema_version=1, level=output_level,
            complete_audit=output_level == 'full')
        if retain_fills:
            result['orders'] = orders
        if not retain_daily:
            for name in ('daily', 'fills', 'audit', 'snapshots', 'execution_constraints'):
                del result[name]
    return result


def replay_paired_targets(spot, perpetual, funding, spot_rules, perpetual_rules, weights, start, end,
        *, capital=10000, spot_capital=5000, fee_rate=.0005,
        slippage_bps=3, participation=.01, fill_ratio=1., liquidate_terminal=True,
        delay_bars=0, reserve_policy=None):
    """Replay [start, end) with separate wallets and explicit hedge mismatch."""
    bars = {f'spot:{s}': frame for s, frame in spot.items()}
    bars.update({f'perp:{s}': frame for s, frame in perpetual.items()})
    rules = {f'spot:{s}': row for s, row in spot_rules.items()}
    rules.update({f'perp:{s}': row for s, row in perpetual_rules.items()})
    settlements = {f'perp:{s}': frame for s, frame in funding.items()}
    last_open = pd.Timestamp(end) - pd.Timedelta(hours=1)
    result = replay(bars, weights, settlements, rules, start, last_open, capital=capital,
        fee_rate=fee_rate, slippage_bps=slippage_bps, participation=participation,
        fill_ratio=fill_ratio, allow_short=True, allow_missing=True,
        delay_bars=delay_bars, reserve_policy=reserve_policy,
        output_level='full', liquidate_terminal=liquidate_terminal,
        spot_symbols=[f'spot:{s}' for s in spot], spot_capital=spot_capital)
    result['weights'] = weights
    inventory = {}
    mismatch = []
    for row in result['fills'].to_dict('records'):
        leg, asset = row['symbol'].split(':', 1)
        inventory[row['symbol']] = inventory.get(row['symbol'], 0.) + row['quantity'] * (1 if row['side'] == 'BUY' else -1)
        mismatch.append(dict(timestamp=row['timestamp'], asset=asset,
            net_underlying_quantity=inventory.get(f'spot:{asset}', 0.) + inventory.get(f'perp:{asset}', 0.)))
    result['hedge_mismatch_after_fills'] = pd.DataFrame(mismatch)
    result['capital_policy'] = dict(total_initial=capital, spot_initial=spot_capital,
        perpetual_initial=capital-spot_capital, transfers=False, borrowing=False)
    return result

