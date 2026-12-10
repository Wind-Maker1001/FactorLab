"""Continuous research orchestration over the public portfolio execution journal."""
from factorlab.integrations.alpaca import models as alpaca_maintenance
from dataclasses import replace
from decimal import Decimal as D, ROUND_DOWN
from hashlib import sha256
from pathlib import Path
import json

from factorlab.integrations.alpaca.strategy_execution import AlpacaDecisionExecution
from factorlab.strategies.protocol import DecisionV2, decision_payload
from factorlab.trading.capital import CapitalPolicyMode
from factorlab.trading.contracts import Market, OrderStatus, Side, TERMINAL
from factorlab.trading.control import TradingController
from factorlab.trading.equity_financing import EconomicCharges
from factorlab.trading.paper import Instrument, PaperBroker, Quote
from factorlab.trading.portfolio_execution import ExecutionQuote, InstrumentRules, SubmissionNotAttempted, PortfolioExecutor, PortfolioStore
from factorlab.trading.storage import PaperStore, decode, dumps


ZERO = D(0)


def validate_quote_coverage(dates, source, execution, symbols):
    """Missing required raw observations terminate selection, never remove interior dates."""
    for day in dates:
        previous = source.benchmark.index[source.benchmark.index < day][-1]
        active = [s for s in symbols if source.bars[s].loc[:previous, 'close'].notna().any()]
        for session, field in ((previous, 'close'), (day, 'open'), (day, 'close')):
            observed = execution.prices(session, active, field)
            missing = set(active) - observed.keys()
            if missing:
                raise ValueError(f'missing raw {field} on {session}: {sorted(missing)}')


def converted_delta(current, delta, *, mode, fractionable, day):
    """C truncates the delta; D preserves fractional long inventory only."""
    if mode == 'C':
        return delta.to_integral_value(rounding=ROUND_DOWN)
    if mode == 'B':
        return delta
    if mode != 'D':
        raise ValueError('mode must be B, C or D')
    target = current + delta
    if not fractionable or not day:
        return delta.to_integral_value(rounding=ROUND_DOWN)
    if target < ZERO and delta < ZERO:
        # A sale may close fractional long inventory before opening integer shorts.
        short_opening = min(-delta, -target)
        return delta + short_opening - short_opening.to_integral_value(rounding=ROUND_DOWN)
    if current < ZERO and delta > ZERO:
        covering = min(delta, -current)
        return delta - covering + covering.to_integral_value(rounding=ROUND_DOWN)
    return delta


class _PaperAdapter:
    maintenance_rate = staticmethod(alpaca_maintenance.maintenance_rate)
    opening_maintenance_per_share = staticmethod(alpaca_maintenance.opening_maintenance_per_share)

    def __init__(self, controller):
        self.controller = controller

    def read_account(self):
        return self.controller.account()

    def submit_order(self, intent):
        def submit():
            from factorlab.trading.contracts import OrderSnapshot
            from factorlab.trading.state import OrderRecord

            broker = self.controller.broker
            previous = broker.state.orders.get(intent.client_order_id)
            if previous is not None:
                if previous.snapshot.intent != intent:
                    raise ValueError('client_order_id reused with different intent')
                if previous.snapshot.reconcile_required:
                    raise ValueError('RECONCILE_REQUIRED: duplicate submission forbidden')
                return broker.query_order(intent.client_order_id)
            price = max(broker.state.quotes[intent.instrument_id].price,
                        intent.limit_price or broker.state.quotes[intent.instrument_id].price)
            if (broker.state.equity_margin is not None and not broker.is_reduction(intent)
                    and broker.margin_policy_reason(intent, price) is not None):
                broker.state.orders[intent.client_order_id] = OrderRecord(
                    OrderSnapshot(intent), self.controller.clock(), price)
                return broker.reject(intent.client_order_id)
            return broker.submit_order(intent)

        return self.controller._atomic(submit)

    def query_order(self, identity):
        if identity not in self.controller.broker.state.orders:
            raise SubmissionNotAttempted(identity)
        return self.controller.broker.query_order(identity)

    def cancel_order(self, identity):
        return self.controller.cancel(identity)


class ContinuousPortfolio:
    """Caller-priced event replay; ownership, cash and fills remain public projections.

    Asset facts are explicit InstrumentRules plus a ``fractionable`` boolean per
    symbol. Supplied specs and limits retain their declared account identities.
    """
    def __init__(self, output_dir, allocations, specs, risk_limits, margin_policy,
                 fee_rate, slippage, asset_facts, mode, now,
                 economic_multipliers=None, account_budget=None, dynamic_budget=False,
                 allocation_policy='legacy'):
        if mode not in {'B', 'C', 'D'}:
            raise ValueError('mode must be B, C or D')
        if not ZERO <= slippage < D(1):
            raise ValueError('slippage must be in [0, 1)')
        if set(allocations) != set(specs) or not specs:
            raise ValueError('matching nonempty allocations and specs required')
        accounts = {spec.account_id for spec in specs.values()}
        if len(accounts) != 1 or any(spec.market != Market.ALPACA_US_EQUITY.value for spec in specs.values()):
            raise ValueError('one Alpaca equity account required')
        self.account_id = next(iter(accounts))
        self.now, self.mode, self.slippage = now, mode, slippage
        self.dynamic_budget, self.allocation_policy = dynamic_budget, allocation_policy
        self.specs, self.asset_facts = dict(specs), asset_facts
        self.multipliers = {'TQQQ': D(3)} if economic_multipliers is None else economic_multipliers
        self.prices, self.session = {}, None
        output = Path(output_dir)
        output.mkdir(parents=True, exist_ok=True)
        self.receipt_dir = output / 'decision-artifacts'
        self.receipt_dir.mkdir(exist_ok=True)
        self.store = PortfolioStore(output / 'continuous-portfolio.sqlite')
        allocated = sum(allocations.values(), ZERO)
        budget = allocated if account_budget is None else account_budget
        if budget < allocated:
            raise ValueError('account budget cannot be smaller than sleeve allocations')
        symbols = sorted({symbol for spec in specs.values() for symbol in spec.symbols})
        broker = PaperBroker(Market.ALPACA_US_EQUITY, self.account_id,
            tuple(Instrument(symbol, 'USD',
                marginable=self.asset_facts[symbol]['marginable'],
                shortable=self.asset_facts[symbol]['shortable'],
                maintenance_requirement=self.asset_facts[symbol]['maintenance_margin_requirement'] / D(100))
                for symbol in symbols), {'USD': budget},
            fee_rate=fee_rate, equity_margin=margin_policy, equity_maintenance=alpaca_maintenance)
        self.paper_store = PaperStore(output / 'continuous-paper.sqlite', continuous_capacity=True)
        self.controller = TradingController(broker, self.paper_store, clock=lambda: self.now)
        self.adapter = _PaperAdapter(self.controller)
        self.executor = PortfolioExecutor(self.adapter, self.store, clock=lambda: self.now)
        self.charges = EconomicCharges(self.store)
        self.executor.capital_policy.configure(account_id=self.account_id, currency='USD',
            budget=budget, fee_rate=fee_rate, mode=CapitalPolicyMode.SHARED_SAME_DIRECTION)
        for owner, capital in allocations.items():
            self.executor.allocate(account_id=self.account_id, strategy_id=owner,
                allocation_id=owner, capital=capital, initial_cash=capital, official_equity=budget)
            self.executor.capital_policy.bind(account_id=self.account_id, strategy_id=owner,
                instance_id=owner, allocation_id=owner, logical_strategy=specs[owner].strategy_id)
        self.executor.configure_portfolio_risk(self.account_id, risk_limits,
            economic_multipliers=self.multipliers)
        if dynamic_budget:
            self.store.portfolio_risk.research_adjustments = (
                lambda account_id, owner, *, currency, through:
                self._dividend_receivables(owner, through=through))
        self.controller.reconcile()

    def close(self):
        self.store.close()
        self.paper_store.close()

    def set_market(self, now, prices, session):
        self.now, self.session = now, session
        self.prices = {symbol: D(str(price)) for symbol, price in prices.items()}
        for symbol, price in self.prices.items():
            self.controller.quote(Quote(symbol, price, now))

    def record_dividend_obligation(self, *, event_id, symbol, per_share, evidence):
        """Recognize evidenced gross dividends without inferring a payment date."""
        identity = 'continuous-dividend:' + sha256(dumps([self.account_id, event_id]).encode()).hexdigest()
        existing = self.store.event_payload(identity)
        terms = dict(event_id=event_id, symbol=symbol, per_share=per_share, evidence=evidence)
        if existing is None:
            entitlements = {owner: quantity * per_share for owner in self.specs
                if (quantity := self.store.holdings(self.account_id, owner).get(symbol, ZERO))}
            with self.store.transaction():
                self.store.record_metadata(identity, dict(terms=terms, effective_at=self.now,
                    entitlements=entitlements))
        else:
            saved = decode(json.loads(existing))
            if dumps(saved['terms']) != dumps(terms):
                raise ValueError('dividend obligation identity conflict')
            entitlements = saved['entitlements']
        effective_at = self.now if existing is None else saved['effective_at']
        for owner, amount in entitlements.items():
            if amount < ZERO:
                self.charges.record(account_id=self.account_id, charge_id=identity + ':' + owner,
                    obligation_id=identity + ':' + owner, kind='SHORT_DIVIDEND', source='SIMULATED',
                    amount=-amount, currency='USD', instrument_id=symbol, effective_at=effective_at,
                    attribution_at=effective_at, owner_weights={owner: D(1)},
                    evidence=dict(source=evidence, ownership=dict(owner=owner, entitlement=amount)))
        return entitlements

    def _dividend_receivables(self, owner, *, through=None):
        from factorlab.trading.portfolio_accounting import ResearchAdjustment
        result = []
        for identity, payload in self.store.db.execute(
                "SELECT id,payload FROM events WHERE id GLOB 'continuous-dividend:*' ORDER BY rowid"):
            event = decode(json.loads(payload))
            amount = event['entitlements'].get(owner, ZERO)
            if amount > ZERO and event['effective_at'] <= (self.now if through is None else through):
                result.append(ResearchAdjustment(identity, 'GROSS_DIVIDEND_RECEIVABLE_UNKNOWN_PAYMENT', amount))
        return tuple(result)

    def snapshot(self):
        risk = self.executor.portfolio_risk_snapshot(self.account_id)
        sleeves = {}
        for sleeve in risk.capital.strategies:
            owner = sleeve.capital.strategy_id
            adjustments = self.charges.adjustments(self.account_id, owner, through=self.now)
            receivables = self._dividend_receivables(owner)
            receivable = sum((item.amount for item in receivables), ZERO)
            adjustment = sum((item.amount for item in adjustments), ZERO) + receivable
            positions = self.store.holdings(self.account_id, owner)
            sleeves[owner] = dict(cash=sleeve.capital.cash, positions=positions,
                nav=sleeve.nav if self.dynamic_budget else sleeve.nav + receivable,
                nav_adjustment=adjustment, dividend_receivable=receivable,
                reserved=sleeve.capital.reserved,
                restricted_short_proceeds=self.store.restricted_short_proceeds(self.account_id, owner),
                short_liability=sum((-q * self.prices[s] for s, q in positions.items() if q < ZERO), ZERO),
                gross_exposure=sum((abs(q) * self.prices[s] for s, q in positions.items()), ZERO),
                net_exposure=sum((q * self.prices[s] for s, q in positions.items()), ZERO),
                effective_gross_exposure=sum((abs(q) * self.prices[s] * self.multipliers.get(s, D(1))
                    for s, q in positions.items()), ZERO),
                effective_net_exposure=sum((q * self.prices[s] * self.multipliers.get(s, D(1))
                    for s, q in positions.items()), ZERO),
                economic_fees=-sum((item.amount for item in adjustments), ZERO), execution_fees=sleeve.fees,
                margin_call=(risk.equity_margin_usage or {}).get(owner, {}).get('maintenance', ZERO)
                    > (risk.equity_margin_usage or {}).get(owner, {}).get('nav', sleeve.nav))
        return dict(risk=risk, sleeves=sleeves,
            nav=risk.official_equity + sum((s['nav_adjustment'] for s in sleeves.values()), ZERO),
            official_nav=risk.official_equity,
            allocated_sleeve_nav=sum((s['nav'] for s in sleeves.values()), ZERO),
            cash=risk.cash,
            unallocated_cash=risk.cash - sum((s['cash'] for s in sleeves.values()), ZERO),
            reservations=sum((s['reserved'] for s in sleeves.values()), ZERO),
            gross_exposure=sum((s['gross_exposure'] for s in sleeves.values()), ZERO),
            net_exposure=sum((s['net_exposure'] for s in sleeves.values()), ZERO),
            effective_gross_exposure=sum((s['effective_gross_exposure'] for s in sleeves.values()), ZERO),
            effective_net_exposure=sum((s['effective_net_exposure'] for s in sleeves.values()), ZERO),
            economic_fees=sum((s['economic_fees'] for s in sleeves.values()), ZERO))

    def allocation(self, owner):
        sleeve = self.snapshot()['sleeves'][owner]
        return {key: sleeve[key] for key in ('cash', 'positions', 'nav_adjustment', 'margin_call')}

    def _rules(self):
        return {symbol: InstrumentRules(**dict(
            {key: value for key, value in facts.items() if key != 'fractionable'},
            quantity_step=D(1) if self.mode == 'C' else facts['quantity_step']))
            for symbol, facts in self.asset_facts.items()}

    def execute(self, owner, event, decision, package_id, input_identity):
        spec = self.specs[owner]
        decision.validate(spec)
        before = self.snapshot()['sleeves'][owner]
        positions = before['positions']
        if decision.kind == 'orders':
            raise ValueError('continuous portfolio requires a target or quantity decision')
        original = {}
        for symbol, value in decision.targets.items():
            current = positions.get(symbol, ZERO)
            if decision.kind in {'target_weight', 'target_weights'}:
                original[symbol] = value * before['nav'] / self.prices[symbol] - current
            elif decision.kind == 'target_quantities':
                original[symbol] = value - current
            else:
                original[symbol] = value
        rules = self._rules()
        converted = {symbol: converted_delta(positions.get(symbol, ZERO), delta,
            mode=self.mode, fractionable=self.asset_facts[symbol]['fractionable'],
            day=rules[symbol].time_in_force == 'DAY') for symbol, delta in original.items()}
        binding = dict(market=spec.market, account_id=self.account_id, instance_id=owner,
            allocation_id=owner, strategy_id=spec.strategy_id)
        converted_spec = replace(spec, decision_kind='quantity_deltas',
            execution=dict(spec.execution, economic_multipliers=self.multipliers))
        sequence = None
        if self.allocation_policy == 'original_order':
            sequence = tuple(order['ticker'] for order in decision.state['last_signal']['orders']
                             if order['ticker'] in converted)
        adapted = DecisionV2('quantity_deltas', converted, state=decision.state,
                             order_sequence=sequence)
        receipt = dict(binding=binding, package_id=package_id,
            event_id=event['event_id'], input_identity=input_identity,
            event=dict(event, binding=binding, allocation=self.allocation(owner),
                context=dict(event.get('context', {}), execution_session=self.session)),
            decision=decision_payload(adapted))
        checkpoint_id = 'continuous-decision:' + sha256(dumps([
            binding, package_id, event['event_id']]).encode()).hexdigest()
        inputs = dict(event=event, decision=decision_payload(decision), input_identity=input_identity)
        input_digest = sha256(dumps(inputs).encode()).hexdigest()
        saved = self.store.event_payload(checkpoint_id)
        if saved is None:
            # Publish the immutable artifact before admitting its journal reference.
            # A crash before admission leaves only an unreferenced content object.
            checkpoint = dict(inputs=inputs, receipt=receipt, original=original,
                converted=converted, positions=positions, prices=self.prices)
            payload = dumps(checkpoint)
            content_digest = sha256(payload.encode()).hexdigest()
            import gzip
            artifact = self.receipt_dir / (content_digest + '.json.gz')
            if not artifact.exists():
                temporary = self.receipt_dir / (content_digest + '.tmp')
                with temporary.open('wb') as stream:
                    with gzip.GzipFile(filename='', mode='wb', fileobj=stream, mtime=0) as compressed:
                        compressed.write(payload.encode('utf-8'))
                    stream.flush()
                    import os
                    os.fsync(stream.fileno())
                temporary.replace(artifact)
            with self.store.transaction():
                self.store.record_metadata(checkpoint_id,
                    dict(input_digest=input_digest, artifact_digest=content_digest))
        else:
            reference = decode(json.loads(saved))
            if reference['input_digest'] != input_digest:
                raise ValueError('continuous decision identity conflict')
            import gzip
            artifact = self.receipt_dir / (reference['artifact_digest'] + '.json.gz')
            if artifact.exists():
                with gzip.open(artifact, 'rt', encoding='utf-8') as stream:
                    payload = stream.read()
            else:
                payload = artifact.with_suffix('').read_text(encoding='utf-8')
            if sha256(payload.encode()).hexdigest() != reference['artifact_digest']:
                raise ValueError('continuous decision artifact content conflict')
            checkpoint = decode(json.loads(payload))
            receipt = checkpoint['receipt']
            original, converted, positions = (checkpoint[key] for key in ('original', 'converted', 'positions'))
        # Public plan provenance refers to the complete immutable input artifact;
        # the large strategy envelope is not copied into bounded journal metadata.
        receipt = dict(receipt, input_identity=dict(checkpoint_id=checkpoint_id, input_digest=input_digest))
        execution = AlpacaDecisionExecution(self.executor, None, converted_spec, binding,
            receipt['event']['allocation'], clock=lambda: self.now,
            allocation_policy=self.allocation_policy)
        execution.execute(receipt)
        identity = execution.plan_id(receipt)
        quotes = {s: ExecutionQuote(s, p * (D(1) - self.slippage),
            p * (D(1) + self.slippage), self.now, self.now, self.session, 'research-event')
            for s, p in self.prices.items()}
        # Public plans contain reduction then increase phases. Each submitted
        # phase receives one explicit fill event, followed by reconciliation.
        for _ in range(4):
            result = self.executor.run_once(identity,
                equity=self.controller.account().official_equity, quotes=quotes, rules=rules, now=self.now)
            filled = False
            for child in self.store.orders(identity):
                order = child['record'].snapshot
                if order.status not in {OrderStatus.SUBMITTED, OrderStatus.PARTIALLY_FILLED} or child['uncertain']:
                    continue
                intent = order.intent
                broker_order = self.controller.broker.state.orders[intent.client_order_id].snapshot
                if (broker_order.status not in {OrderStatus.SUBMITTED, OrderStatus.PARTIALLY_FILLED}
                        or broker_order.reconcile_required):
                    continue
                price = self.prices[intent.instrument_id] * (
                    D(1) + self.slippage if intent.side == Side.BUY else D(1) - self.slippage)
                filled |= self.controller.fill(intent.client_order_id,
                    intent.quantity - order.cumulative_filled_quantity, price) is not None
            if not filled:
                break
        from factorlab.research.execution_rejections import rejection_receipt
        rejection_evidence = rejection_receipt(self.store, identity, result.reasons)
        details = {}
        for child in self.store.orders(identity):
            order = child['record'].snapshot
            symbol = order.intent.instrument_id
            row = details.setdefault(symbol, dict(filled_quantity=ZERO, notional=ZERO, fees=ZERO, rejections=[]))
            sign = D(1) if order.intent.side == Side.BUY else D(-1)
            row['filled_quantity'] += sign * order.cumulative_filled_quantity
            confirmation = self.controller.broker.state.confirmations.get(order.intent.client_order_id)
            row['notional'] += sign * order.cumulative_filled_quantity * (
                confirmation.fill_price if confirmation and confirmation.fill_price is not None else ZERO)
            row['fees'] += order.cumulative_fee
            if order.status.value == 'REJECTED':
                for source in rejection_evidence['rejection_sources'][symbol]:
                    if source not in row['rejections']:
                        row['rejections'].append(source)
        for symbol in original:
            row = details.setdefault(symbol, dict(filled_quantity=ZERO, notional=ZERO, fees=ZERO, rejections=[]))
            if symbol in result.reasons and result.reasons[symbol] not in row['rejections']:
                row['rejections'].append(result.reasons[symbol])
            row.update(original_quantity=original[symbol], converted_quantity=converted[symbol],
                target_notional=(positions.get(symbol, ZERO) + original[symbol]) * self.prices[symbol],
                truncated_notional=(original[symbol] - converted[symbol]) * self.prices[symbol],
                rejected_notional=(converted[symbol] - row['filled_quantity']) * self.prices[symbol])
        return dict(plan_id=identity, original_decision=decision_payload(decision),
            original_quantities=original, converted_quantities=converted, symbols=details,
            trade_target_notional={s: q * self.prices[s] for s, q in original.items()},
            target_position_notional={s: (positions.get(s, ZERO) + q) * self.prices[s] for s, q in original.items()},
            omitted_notional={s: (original[s] - converted[s]) * self.prices[s] for s in original},
            phase=result.phase, rejections=dict(result.reasons),
            **rejection_evidence, current_state=self.snapshot())

    def close_session(self):
        """Expire DAY plans once and reconcile authoritative cancellation events."""
        results = []
        for identity, in self.store.db.execute(
                'SELECT id FROM portfolio_plans WHERE account=? AND session=? ORDER BY rowid',
                (self.account_id, self.session)).fetchall():
            plan = self.store.plan(identity)
            if plan['phase'] in {'COMPLETE', 'ABANDONED'}:
                continue
            if all(self.asset_facts[symbol].get('time_in_force', 'GTC') == 'DAY'
                   for symbol in plan['request']['owned']):
                results.append(self.executor.expire(identity, reason='DAY_SESSION_END'))
            else:
                for child in self.store.orders(identity):
                    order = child['record'].snapshot
                    if order.intent.time_in_force == 'DAY' and (order.status not in TERMINAL or child['uncertain']):
                        self.executor.cancel(identity, order.intent.client_order_id)
        self.executor.reconcile(self.account_id)
        return tuple(results)

    def accrue(self, start, end, annual_finance, annual_stock_borrow, annual_qqq_borrow):
        if self.now != start:
            raise ValueError('accrual requires the prior close market and holdings at start')
        events = []
        snapshot = self.snapshot()
        for owner, sleeve in snapshot['sleeves'].items():
            # Outstanding short-sale proceeds retain their fill basis; price changes
            # affect the liability and maintenance, not the historical proceeds.
            economic_cash = sleeve['cash'] + sleeve['nav_adjustment'] - sleeve.get('dividend_receivable', ZERO)
            principals = [('USD', 'FINANCING_INTEREST',
                max(ZERO, sleeve['restricted_short_proceeds'] - economic_cash), annual_finance)]
            principals += [(symbol, 'BORROW_FEE', -quantity * self.prices[symbol],
                annual_qqq_borrow if symbol == 'QQQ' else annual_stock_borrow)
                for symbol, quantity in sleeve['positions'].items() if quantity < ZERO]
            for symbol, kind, principal, rate in principals:
                if principal == ZERO:
                    continue
                key = sha256(dumps([owner, symbol, kind, start, end]).encode()).hexdigest()
                events.append(self.charges.accrue(account_id=self.account_id,
                    charge_id=key, obligation_id=key, kind=kind, principal=principal,
                    annual_rate=rate, start=start, end=end, day_count='ACT/365F',
                    settlement_quantum=D('0.00000001'), currency='USD', instrument_id=symbol,
                    owner_weights={owner: D(1)}, evidence=dict(source='continuous-research',
                        ownership=dict(owner=owner, at=start, positions=sleeve['positions']),
                        principal=dict(at=start, amount=principal), rate=dict(annual_rate=rate))))
        return tuple(events)
