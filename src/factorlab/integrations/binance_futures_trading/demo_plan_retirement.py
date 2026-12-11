"""GET-only evidence and exact-identity retirement of an existing Demo plan."""
from contextlib import ExitStack, closing
import json
import os
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from factorlab.trading.portfolio_execution import OrderAbsent, SubmissionNotAttempted, plan_identity
from factorlab.trading.storage import decode
from .demo_runtime import journal_id, operator_lock, portfolio_path, private_binding
from .demo_session import DemoSession
from .protocol import (
    Environment, FuturesClient, ReadOnlyNetworkTransport, SafetyBlocked, credential_account_id,
)


def read_existing(path):
    """Open an existing ledger without schema initialization or recovery writes."""
    return sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)


def retirement_portfolio_path(root, account_id):
    """Require one unambiguous execution-root or legacy account portfolio."""
    candidates = [portfolio_path(root), portfolio_path(root / journal_id(account_id))]
    present = [path for path in candidates if path.exists()]
    if len(present) > 1:
        raise SafetyBlocked('ambiguous retirement portfolio ledgers at state root and account journal')
    if not present:
        raise SafetyBlocked('existing retirement portfolio ledger required')
    return present[0]


def retirement_root():
    configured = os.environ.get('FACTORLAB_DEMO_STATE_ROOT')
    root = Path(configured) if configured else Path(os.environ['LOCALAPPDATA']) / 'FactorLab' / 'BinanceDemo'
    if not root.is_absolute() or not root.is_dir():
        raise SafetyBlocked('retirement requires an existing absolute Demo state root')
    return root.resolve()


def validate_target(capital, controller, protocol, *, binding, plan_id, account_id,
                    instance_id, allocation_id, decision_id, client_order_ids):
    """Bind both journals and the complete child set before freezing anything."""
    if binding['account_id'] != account_id or binding.get('journal_id') != journal_id(account_id):
        raise SafetyBlocked('retirement account binding mismatch')
    row = protocol.execute('SELECT account FROM futures_meta WHERE id=1').fetchone()
    if row != (account_id,):
        raise SafetyBlocked('retirement protocol account mismatch')
    row = capital.execute('SELECT payload FROM portfolio_plans WHERE id=?', (plan_id,)).fetchone()
    if row is None:
        raise SafetyBlocked('unknown retirement plan')
    plan = decode(json.loads(row[0]))
    request = plan['request']
    if (request['account'], request['strategy'], request['rebalance_id']) != (
            account_id, instance_id, decision_id):
        raise SafetyBlocked('retirement plan identity mismatch')
    row = controller.execute('SELECT payload,completed FROM demo_instance_outbox WHERE id=?',
                             (decision_id,)).fetchone()
    if row is None or row[1] not in (0, 2):
        raise SafetyBlocked('retirement requires an outstanding or retired decision')
    accepted = decode(json.loads(row[0]))
    receipt = accepted['receipt']
    expected = receipt['binding']
    if (expected['account_id'], expected['instance_id'], expected['allocation_id'], expected['market']) != (
            account_id, instance_id, allocation_id, 'BINANCE_USDM'):
        raise SafetyBlocked('retirement decision binding mismatch')
    if (plan_id != plan_identity(account_id, instance_id, receipt['event_id'], decision_id)
            or request['version'] != receipt['package_id'] or request['session'] != receipt['event_id']):
        raise SafetyBlocked('retirement receipt/plan mismatch')
    configured = controller.execute('SELECT payload FROM events WHERE id=?',
                                    ('demo:instance:' + instance_id,)).fetchone()
    if configured is None or decode(json.loads(configured[0]))['binding'] != expected:
        raise SafetyBlocked('retirement qualified owner mismatch')
    allocation = capital.execute('SELECT allocation FROM portfolio_allocations WHERE account=? AND strategy=?',
                                 (account_id, instance_id)).fetchone()
    if allocation != (allocation_id,):
        raise SafetyBlocked('retirement allocation mismatch')
    children = [decode(json.loads(raw)) for raw, in capital.execute(
        'SELECT payload FROM portfolio_orders WHERE plan=? ORDER BY id', (plan_id,))]
    actual = [child['record'].snapshot.intent.client_order_id for child in children]
    if not actual or len(client_order_ids) != len(set(client_order_ids)) or set(actual) != set(client_order_ids):
        raise SafetyBlocked('retirement requires the exact complete original child set')
    for child in children:
        intent = child['record'].snapshot.intent
        owner = controller.execute(
            'SELECT instance_id,allocation_id,symbol FROM demo_order_owners WHERE client_id=?',
            (intent.client_order_id,)).fetchone()
        if owner is not None and owner != (instance_id, allocation_id, intent.instrument_id):
            raise SafetyBlocked('retirement child belongs to a different owner')
        if intent.instrument_id not in request['owned'] or intent.market.value != 'BINANCE_USDM':
            raise SafetyBlocked('retirement child is outside qualified Demo ownership')
        if owner is not None:
            saved = controller.execute('SELECT payload FROM events WHERE id=?',
                ('demo:owned-intent:' + intent.client_order_id,)).fetchone()
            if saved is None or decode(json.loads(saved[0])) != intent:
                raise SafetyBlocked('retirement child differs from durable owned intent')
    direct = {intent.client_order_id: intent for intent in accepted['intents']}
    if direct and (set(direct) != set(actual) or any(
            direct[child['record'].snapshot.intent.client_order_id] != child['record'].snapshot.intent
            for child in children)):
        raise SafetyBlocked('retirement outbox child set mismatch')
    # A receipt may own only its deterministically identified plan.
    linked = [decode(json.loads(raw))['id'] for raw, in capital.execute(
        'SELECT payload FROM portfolio_plans WHERE account=?', (account_id,))
        if decode(json.loads(raw))['request']['rebalance_id'] == decision_id]
    if linked != [plan_id]:
        raise SafetyBlocked('retirement decision has ambiguous plan ownership')
    if row[1] == 2:
        from factorlab.trading.portfolio_execution import locally_retired
        if (plan.get('retirement_mode') != 'UNSUBMITTED_ONLY' or not plan.get('stop_reason')
                or not all(locally_retired(capital, plan, child) for child in children)):
            raise SafetyBlocked('completed decision lacks safe retirement evidence')
    return plan, accepted, children, row[1]


class RetirementEvidence:
    """Read evidence without a session, controller, account recovery, or order writes."""
    def __init__(self, client, protocol, children):
        self.client, self.protocol = client, protocol
        self.symbols = {child['record'].snapshot.intent.client_order_id:
                        child['record'].snapshot.intent.instrument_id for child in children}
        self.evidence = {child['record'].snapshot.intent.client_order_id: dict(
            status='LOCAL_STATE', order_status=child['record'].snapshot.status.value,
            filled_quantity=str(child['record'].snapshot.cumulative_filled_quantity)) for child in children}
        self.calibrated = False

    def query_order(self, client_order_id):
        from factorlab.errors import DataQualityError
        from .protocol import ExchangeError
        try:
            return self._query_order(client_order_id)
        except (DataQualityError, ExchangeError, SafetyBlocked) as error:
            self.evidence[client_order_id]['blocking_reason'] = str(error)
            raise OrderAbsent(client_order_id) from error

    def _query_order(self, client_order_id):
        if not self.calibrated:
            self.client.sync_time()
            self.calibrated = True
        symbol = self.symbols[client_order_id]
        present = self.protocol.execute('SELECT 1 FROM futures_orders WHERE id=?',
                                        (client_order_id,)).fetchone() is not None
        self.evidence[client_order_id] = dict(status='UNKNOWN', protocol_record=present)
        read = lambda: self.client.request('GET', '/fapi/v1/order',
            dict(symbol=symbol, origClientOrderId=client_order_id))
        if not present:
            DemoSession._require_absent(SimpleNamespace(client=self.client, symbol=symbol),
                                        client_order_id, symbol=symbol, read=read)
            self.evidence[client_order_id]['status'] = 'CONFIRMED_UNSENT'
            raise SubmissionNotAttempted(client_order_id)
        from .protocol import ExchangeError
        try:
            payload = read()
        except ExchangeError as error:
            if error.code != -2013 or error.category != 'ORDER_NOT_FOUND':
                raise
            self.evidence[client_order_id]['status'] = 'ABSENT_WITH_PROTOCOL_RECORD'
        else:
            if payload.get('clientOrderId') != client_order_id or payload.get('symbol') != symbol:
                raise SafetyBlocked('retirement original order response identity mismatch')
            self.evidence[client_order_id]['status'] = payload.get('status', 'UNKNOWN')
        raise OrderAbsent(client_order_id)


def run(args, store, requests, *, root=None, client_factory=None):
    root = retirement_root() if root is None else Path(root)
    if not args.reason.strip():
        raise SafetyBlocked('retirement requires a nonempty reason')
    with operator_lock(root):
        binding = private_binding(store)
        credential = store.read()
        if credential is None or credential.environment is not Environment.DEMO or credential_account_id(
                Environment.DEMO, credential.key) != args.account_id:
            raise SafetyBlocked('retirement requires the bound Demo credential')
        directory = root / journal_id(args.account_id)
        capital_path = retirement_portfolio_path(root, args.account_id)
        with ExitStack() as stack:
            capital = stack.enter_context(closing(read_existing(capital_path)))
            controller = stack.enter_context(closing(read_existing(directory / 'controller.sqlite3')))
            protocol = stack.enter_context(closing(read_existing(directory / 'protocol.sqlite3')))
            plan, accepted, children, completed = validate_target(capital, controller, protocol,
                binding=binding, plan_id=args.plan_id, account_id=args.account_id,
                instance_id=args.instance_id, allocation_id=args.allocation_id,
                decision_id=args.decision_id, client_order_ids=args.client_order_id)
            if client_factory is None:
                class CountedReads(ReadOnlyNetworkTransport):
                    def __call__(self, request, timeout):
                        requests[request.method] += 1
                        return super().__call__(request, timeout)
                client = FuturesClient(credential, environment=Environment.DEMO,
                    transport=CountedReads(permit_account_read=True, environment=Environment.DEMO))
            else:
                client = client_factory(credential, requests)
            broker = RetirementEvidence(client, protocol, children)
            result = dict(plan_id=args.plan_id, decision_id=args.decision_id,
                account_id=args.account_id, instance_id=args.instance_id, allocation_id=args.allocation_id,
                apply=args.apply, reason=args.reason, phase=plan['phase'], outbox_completed=completed,
                orders=broker.evidence, remote_changes=0)
            if args.apply:
                from factorlab.trading.portfolio_execution import PortfolioExecutor, PortfolioStore
                from factorlab.trading.storage import PaperStore
                from .demo_instance_owner import DemoInstanceOwner
                portfolio = stack.enter_context(closing(PortfolioStore(capital_path)))
                outbox = stack.enter_context(closing(PaperStore(directory / 'controller.sqlite3')))
                executor = PortfolioExecutor(broker, portfolio, quote_currency='USDT')
                outcome = DemoInstanceOwner.retire_plan(executor, outbox, args.plan_id,
                    decision_id=args.decision_id, reason=args.reason)
                from factorlab.trading.portfolio_execution import locally_retired
                saved_plan = portfolio.plan(args.plan_id)
                for child in portfolio.orders(args.plan_id):
                    if locally_retired(portfolio.db, saved_plan, child):
                        key = child['record'].snapshot.intent.client_order_id
                        broker.evidence[key]['status'] = 'LOCALLY_RETIRED'
                result.update(phase=outcome.phase,
                    outbox_completed=outbox.db.execute('SELECT completed FROM demo_instance_outbox WHERE id=?',
                                                      (args.decision_id,)).fetchone()[0])
                result['status'] = ('DEMO_PLAN_RETIRED' if result['outbox_completed'] == 2
                                    else 'DEMO_PLAN_RETIREMENT_WAITING')
            else:
                from factorlab.trading.contracts import OrderStatus
                from factorlab.trading.portfolio_execution import locally_retired
                from .protocol import ExchangeError
                for child in children:
                    snapshot = child['record'].snapshot
                    key = snapshot.intent.client_order_id
                    if locally_retired(capital, plan, child):
                        broker.evidence[key] = dict(status='LOCALLY_RETIRED')
                        continue
                    if snapshot.status is not OrderStatus.NEW or snapshot.cumulative_filled_quantity:
                        broker.evidence[key]['blocking_reason'] = 'NOT_UNSUBMITTED_LOCAL_STATE'
                        continue
                    try:
                        broker.query_order(key)
                    except SubmissionNotAttempted:
                        pass
                    except (OrderAbsent, TimeoutError, ConnectionError, ExchangeError, SafetyBlocked) as error:
                        broker.evidence[key]['blocking_reason'] = type(error).__name__
                result['ready'] = all(item['status'] in {'CONFIRMED_UNSENT', 'LOCALLY_RETIRED'}
                                      for item in broker.evidence.values())
                result['status'] = 'DEMO_PLAN_RETIREMENT_PREVIEW'
            return result
