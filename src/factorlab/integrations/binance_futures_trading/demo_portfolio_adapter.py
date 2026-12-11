"""Shared portfolio execution through the existing Demo account owner."""
from dataclasses import replace

from factorlab.trading.control import RiskRejected
from factorlab.trading.portfolio_execution import SubmissionNotAttempted
from .demo_allocations import DemoAllocations
from .network import DemoWriteRefused
from .protocol import OrderAdmissionRejected, OutcomeUnknown, SafetyBlocked


class DemoPortfolioAdapter:
    """Reserve full order notional against explicitly funded instance capital.

    Exchange leverage does not enlarge instance buying power. Official margin
    facts remain separate from this capital constraint. The original 7 USDT grid
    and 20 USDT portfolio sleeves must be adopted before funding new instances;
    account-wide dispatch and exit budgets remain owned by DemoRuntime.
    """

    def __init__(self, session, *, capability, funding_since=None):
        self.funding_since = funding_since
        self.session = session
        self.capability = capability
        self.owners = DemoAllocations(session.controller)

    def read_account(self):
        return self.session.gateway.read_account()

    def risk_account(self, account):
        return self.session.adapter.risk_account(account)

    def exchange_intervention_facts(self):
        return self.session.adapter.exchange_intervention_facts()

    def funding_events(self):
        events = self.session.adapter.funding_events()
        if self.funding_since is None:
            return events
        return tuple(event for event in events if event.event_time >= self.funding_since)

    def funding_coverage(self):
        coverage = self.session.adapter.funding_coverage()
        if coverage is None or self.funding_since is None:
            return coverage
        return dict(coverage, complete=coverage['complete'] and
            coverage['covered_from_ms'] <= int(self.funding_since.timestamp() * 1000))

    def margin_facts(self):
        return self.session.adapter.read_facts(sync_funding=True)

    def capital_facts(self):
        session = self.session
        initial = None
        if not session._protocol_ids():
            initial = session.adapter.read_facts()
        account = session.gateway.recover(session.controller, initial_facts=initial)
        return account, session.adapter.facts

    def observed_margin_facts(self):
        return self.session.adapter.facts

    def _confirmed(self, client_id):
        record, notional = self.session.adapter._load(client_id)
        if record.snapshot.reconcile_required:
            raise OutcomeUnknown('Demo order requires original-identity reconciliation')
        event = self.session.gateway.state.confirmations[client_id]
        return replace(event, cumulative_filled_notional=notional)

    def _owner(self, client_id):
        owner = self.owners.owner(client_id)
        if owner is not None:
            return owner
        from factorlab.trading.storage import decode
        import json
        capital = self.session.controller.demo_portfolio_store
        row = capital.db.execute(
            'SELECT p.strategy,o.payload FROM portfolio_orders o JOIN portfolio_plans p ON p.id=o.plan '
            'WHERE o.id=? AND p.account=?', (client_id, self.session.adapter.account_id)).fetchone()
        if row is None:
            return None
        instance, raw = row
        allocation = capital.allocation(self.session.adapter.account_id, instance)
        if allocation is None:
            raise SafetyBlocked('generated portfolio order requires funded instance ownership')
        intent = decode(json.loads(raw))['record'].snapshot.intent
        self.owners.claim(intent, instance_id=instance, allocation_id=allocation['allocation_id'])
        return self.owners.owner(client_id)

    def submit_risk_checked(self, intent, admit):
        return self.submit_order(intent, risk_admission=admit)

    def submit_order(self, intent, *, risk_admission=None):
        owner = self._owner(intent.client_order_id)
        if owner is None or owner[2] != intent.instrument_id:
            raise SafetyBlocked('durable instance order ownership required')
        authorization, guard = self.capability(intent, owner)
        options = {} if risk_admission is None else dict(risk_admission=risk_admission)
        try:
            self.session.submit_instance_intent(intent, instance_id=owner[0],
                allocation_id=owner[1], authorization=authorization, guard=guard, **options)
        except DemoWriteRefused as error:
            raise SubmissionNotAttempted(intent.client_order_id) from error
        except (OrderAdmissionRejected, RiskRejected) as error:
            if isinstance(error, RiskRejected):
                if error.decision.reason not in {'QUANTITY_FILTER', 'PRICE_FILTER', 'MIN_NOTIONAL',
                                                 'UNSUPPORTED_ORDER_TYPE'}:
                    raise
                evidence = error.decision.limits_snapshot
            else:
                evidence = error.evidence
            from decimal import Decimal
            from factorlab.trading import OrderEvent, OrderStatus
            event = OrderEvent(intent.client_order_id, None, OrderStatus.REJECTED, Decimal('0'),
                None, self.session._now(), 'demo-local-order-rejection',
                'demo:order-rejection:' + intent.client_order_id)
            store = self.session.controller.store
            with store.transaction():
                store.record_metadata(event.event_id, dict(event=event, intent=intent,
                    reason=str(error), evidence=evidence))
            return event
        return self._confirmed(intent.client_order_id)

    def query_orders(self, client_order_ids):
        """Read original identities concurrently; consume responses on the owner thread."""
        from concurrent.futures import ThreadPoolExecutor

        self.session.adapter._validate_network_identity()
        requests = {}
        for client_id in client_order_ids:
            owner = self._owner(client_id)
            if owner is None:
                raise SafetyBlocked('durable instance order ownership required')
            if self.session.controller.store.event_payload('demo:order-rejection:' + client_id) is not None:
                continue
            requests[client_id] = dict(symbol=owner[2], origClientOrderId=client_id)
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix='demo-order-recovery') as pool:
            responses = {client_id: pool.submit(self.session.client.request, 'GET',
                '/fapi/v1/order', parameters) for client_id, parameters in requests.items()}
        return lambda client_id: self.query_order(client_id, read=lambda: responses[client_id].result())

    def query_order(self, client_order_id, *, read=None):
        from factorlab.errors import DataQualityError
        from factorlab.trading.portfolio_execution import OrderAbsent
        from .protocol import ExchangeError

        try:
            return self._query_order(client_order_id, read=read)
        except ExchangeError as error:
            if error.code == -2013 and error.category == 'ORDER_NOT_FOUND':
                raise OrderAbsent(client_order_id) from error
            raise
        except DataQualityError as error:
            category = getattr(error, 'category', None)
            if category == 'TRANSPORT_TIMEOUT':
                raise TimeoutError('Demo order read timed out') from error
            if category == 'TRANSPORT_ERROR':
                raise ConnectionError('Demo order read failed') from error
            raise

    def _query_order(self, client_order_id, *, read=None):
        from factorlab.trading.storage import decode
        import json
        owner = self._owner(client_order_id)
        if owner is None:
            raise SafetyBlocked('durable instance order ownership required')
        rejected = self.session.controller.store.event_payload('demo:order-rejection:' + client_order_id)
        if rejected is not None:
            return decode(json.loads(rejected))['event']
        if client_order_id not in self.session._protocol_ids():
            # The adapter commits its intent before every POST. Missing local
            # evidence plus official absence proves this identity was not sent.
            options = {} if read is None else dict(read=read)
            self.session._require_absent(client_order_id, symbol=owner[2], **options)
            raise SubmissionNotAttempted(client_order_id)
        event = (self.session.adapter.query_order(client_order_id) if read is None
                 else self.session.adapter.query_order(client_order_id, read=read))
        self.session.controller._atomic(lambda: self.session.gateway._confirm(event))
        return self._confirmed(client_order_id)

    def cancel_order(self, client_order_id):
        owner = self._owner(client_order_id)
        if owner is None:
            raise SafetyBlocked('durable instance order ownership required')
        intent = self.session.adapter.order(client_order_id).intent
        authorization, guard = self.capability(intent, owner)
        self.session.client.transport.authorizations[client_order_id] = authorization
        self.session._instance_guards[client_order_id] = guard
        self.session.cancel(client_order_id)
        return self._confirmed(client_order_id)
