"""Explicitly attributed official Alpaca economic activity receipts."""
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from copy import deepcopy

from factorlab.trading.contracts import utc
from factorlab.trading.storage import decode, dumps

from factorlab.trading.equity_financing import EconomicCharges, _identity


ACTIVITY_SEMANTICS = 'https://docs.alpaca.markets/docs/account-activities'
DEFAULT_COST_RULES = ({
    'activity_type': 'INT', 'match': {}, 'kind': 'FINANCING_INTEREST',
    'evidence': {'contract': ACTIVITY_SEMANTICS,
                 'meaning': 'INT: Interest (credit/margin); negative net_amount is a debit'},
},)


class OfficialCostCollector:
    """Collect official receipts, classify evidenced exact contracts, and post once.

    Rules carry activity_type, exact match fields, kind, and semantic evidence.
    FEE rules must match a documented discriminator beyond activity_type; generic
    FEE and description substring heuristics never identify borrow costs.
    historical_basis(receipt, kind) returns attribute_activity's obligation,
    currency, instrument, effective time, ownership and confirmation evidence,
    or None when historical ownership/settlement evidence is not available yet.
    Pending receipts survive cursor advancement and are retried on each host tick.
    """

    def __init__(self, charges, adapter, *, account_id, start, overlap, rules,
                 historical_basis):
        utc(start)
        if overlap <= timedelta(0):
            raise ValueError('positive official activity lookback required')
        for rule in rules:
            if rule['activity_type'] in {'SSP', 'DIV', 'DIVNRA', 'DIVFEE'}:
                raise ValueError('corporate receipt already owned by corporate action journal')
            if not rule['evidence'] or not rule['activity_type']:
                raise ValueError('evidenced official activity semantics required')
            if rule['activity_type'] == 'FEE' and not rule['match']:
                raise ValueError('generic FEE cannot classify a financing cost')
            if rule['kind'] not in {'FINANCING_INTEREST', 'BORROW_FEE', 'SHORT_DIVIDEND'}:
                raise ValueError('economic cost kind required')
        self.charges, self.adapter = charges, adapter
        self.account_id, self.start, self.overlap = account_id, start, overlap
        self.rules, self.historical_basis = tuple(rules), historical_basis
        self.prefix = 'alpaca-cost:' + sha256(account_id.encode()).hexdigest() + ':'
        charges.store.db.executescript('''
            CREATE TABLE IF NOT EXISTS financing_receipts (
                account TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL,
                posted INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(account,id));
            CREATE INDEX IF NOT EXISTS financing_receipts_pending
                ON financing_receipts(account,id) WHERE posted=0;
            CREATE TABLE IF NOT EXISTS financing_scan (
                account TEXT PRIMARY KEY, through TEXT NOT NULL);
        ''')

    def _rows(self, category):
        return [decode(json.loads(payload)) for payload, in self.charges.store.db.execute(
            'SELECT payload FROM events WHERE id GLOB ? ORDER BY rowid',
            (self.prefix + category + ':*',))]

    def tick(self, *, through):
        """Use existing adapter pagination and host tick; no independent worker."""
        utc(through)
        watermark = self.charges.store.db.execute(
            'SELECT through FROM financing_scan WHERE account=?', (self.account_id,)).fetchone()
        after = max(self.start, (datetime.fromisoformat(watermark[0]) if watermark
                                 else self.start) - self.overlap)
        receipts = self.adapter.read_account_activities(after=after.isoformat())
        store = self.charges.store
        with store.transaction():
            for receipt in receipts:
                if receipt['activity_type'] not in {'INT', 'FEE', *(rule['activity_type'] for rule in self.rules)}:
                    continue
                identity = receipt['id']
                if not identity or not receipt['activity_type']:
                    raise ValueError('identified official activity required')
                # Pending -> executed is an official lifecycle update, not an
                # immutable receipt conflict. Keep every observed version.
                digest = sha256(dumps(receipt).encode()).hexdigest()
                store.record_metadata(self.prefix + 'receipt:' + identity + ':' + digest,
                                      {'receipt': receipt})
                prior = store.db.execute('SELECT payload,posted FROM financing_receipts WHERE account=? AND id=?',
                                         (self.account_id, identity)).fetchone()
                if prior is not None and prior[1] and prior[0] != dumps(receipt):
                    raise ValueError('settled official cost receipt changed: ' + identity)
                store.db.execute('INSERT INTO financing_receipts(account,id,payload) VALUES (?,?,?) '
                                 'ON CONFLICT(account,id) DO UPDATE SET payload=excluded.payload',
                                 (self.account_id, identity, dumps(receipt)))
            scan = {'after': after, 'through': through}
            store.record_metadata(self.prefix + 'scan:' + sha256(dumps(scan).encode()).hexdigest(), scan)
            store.db.execute('INSERT INTO financing_scan VALUES (?,?) ON CONFLICT(account) '
                             'DO UPDATE SET through=excluded.through',
                             (self.account_id, through.isoformat()))
        latest = [(identity, decode(json.loads(payload))) for identity, payload in store.db.execute(
            'SELECT id,payload FROM financing_receipts WHERE account=? AND posted=0 ORDER BY id',
            (self.account_id,))]
        posted, pending, unclassified = [], [], []
        for identity, receipt in latest:
            matches = [rule for rule in self.rules
                       if receipt['activity_type'] == rule['activity_type']
                       and all(receipt.get(key) == value for key, value in rule['match'].items())]
            if len(matches) > 1:
                raise ValueError('ambiguous official cost semantics: ' + identity)
            if not matches:
                unclassified.append(identity)
                continue
            if Decimal(str(receipt['net_amount'])) >= 0:
                continue
            rule = matches[0]
            basis = self.historical_basis(receipt, rule['kind'])
            if basis is None:
                pending.append(identity)
                continue
            posted.append(attribute_activity(self.charges, account_id=self.account_id,
                receipt=receipt, kind=rule['kind'], semantic_evidence=rule['evidence'],
                cash_posted_at=through, **basis))
            with store.transaction():
                store.db.execute('UPDATE financing_receipts SET posted=1 WHERE account=? AND id=?',
                                 (self.account_id, identity))
        return {'actual': tuple(posted), 'pending': tuple(pending),
                'unclassified': tuple(unclassified)}


def attribute_activity(charges: EconomicCharges, *, account_id, receipt,
                       obligation_id, kind, currency, instrument_id, effective_at,
                       owner_weights, ownership_evidence, semantic_evidence,
                       confirmation_evidence, cash_posted_at=None):
    """Post an explicitly classified, confirmed debit from an official receipt.

    The caller supplies evidence establishing the economic meaning and confirmed
    status of this exact activity. Neither activity_type nor free-form description
    is automatically classified. The verbatim receipt and classification evidence
    are journaled with the original event-time owner allocation. net_amount is the
    signed actual settlement amount, not an estimated fee or inferred rate.
    """
    if not receipt.get('id') or not receipt.get('activity_type'):
        raise ValueError('identified official activity receipt required')
    if not semantic_evidence or not confirmation_evidence:
        raise ValueError('explicit economic classification and confirmation evidence required')
    amount = Decimal(str(receipt['net_amount']))
    if not amount.is_finite() or amount >= 0:
        raise ValueError('official negative settlement amount required')
    if receipt.get('symbol') not in (None, '', instrument_id):
        raise ValueError('official receipt instrument conflict')
    posting = {}
    if cash_posted_at is not None:
        utc(cash_posted_at)
        prior = charges.store.event_payload(_identity(account_id, 'alpaca-activity:' + receipt['id']))
        if prior is not None:
            posting = {key: value for key, value in decode(json.loads(prior))['evidence'].items()
                       if key == 'cash_posted_at'}
        else:
            posting = {'cash_posted_at': cash_posted_at}
    return charges.record(account_id=account_id,
        charge_id='alpaca-activity:' + receipt['id'], obligation_id=obligation_id,
        kind=kind, source='BROKER', amount=amount.copy_negate(), currency=currency,
        instrument_id=instrument_id, effective_at=effective_at,
        owner_weights=owner_weights, attribution_at=effective_at,
        evidence={'source': dict(receipt), 'ownership': ownership_evidence,
                  'classification': semantic_evidence, 'confirmation': confirmation_evidence, **posting})


class FinancingLifecycle:
    """Existing-host-tick financing model and official settlement collector.

    Configuration supplies currency, activity_start, lookback_days, funding and/or
    borrow models (annual_rate, rate_evidence, day_count, settlement_quantum),
    optional extra cost_rules, and receipt_mappings keyed by official receipt ID.
    Each mapping names a historical snapshot_id, effective_at, obligation_id and
    instrument_id; it can select a simulated charge via charge_id to reconcile an
    exact modeled liability. No booking-date/holding-time equivalence is assumed.
    The explicit simulation model holds the previous observed mark constant until
    the next tick, but never carries ownership across an economic mutation.
    """

    def __init__(self, store, adapter, account_id, configuration):
        self.store, self.account_id, self.configuration = store, account_id, configuration
        self.charges = EconomicCharges(store)
        store.db.executescript('''
            CREATE TABLE IF NOT EXISTS financing_observations (
                sequence INTEGER PRIMARY KEY, account TEXT NOT NULL, id TEXT NOT NULL UNIQUE,
                previous TEXT, done INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS financing_observations_latest
                ON financing_observations(account,sequence DESC);
            CREATE INDEX IF NOT EXISTS financing_observations_pending
                ON financing_observations(account,sequence) WHERE done=0;
            CREATE TABLE IF NOT EXISTS financing_rounding (
                account TEXT NOT NULL, model TEXT NOT NULL, symbol TEXT NOT NULL,
                payload TEXT NOT NULL, PRIMARY KEY(account,model,symbol));
        ''')
        self.prefix = 'financing-basis:' + sha256(account_id.encode()).hexdigest() + ':'
        self.collector = OfficialCostCollector(self.charges, adapter,
            account_id=account_id, start=self._time(configuration['activity_start']),
            overlap=timedelta(days=configuration['lookback_days']),
            rules=(*DEFAULT_COST_RULES, *configuration.get('cost_rules', ())),
            historical_basis=self._historical_basis)
        for name in ('funding', 'borrow'):
            model = configuration.get(name)
            if model is not None:
                if not model['rate_evidence']:
                    raise ValueError('explicit configured rate provenance required')
                if model['day_count'] not in ('ACT/360', 'ACT/365F'):
                    raise ValueError('explicit day count required')
                rate = Decimal(str(model['annual_rate']))
                quantum = Decimal(str(model['settlement_quantum']))
                if not rate.is_finite() or rate < 0:
                    raise ValueError('finite nonnegative configured rate required')
                if (not quantum.is_finite() or quantum <= 0
                        or quantum.normalize().as_tuple().digits != (1,)):
                    raise ValueError('power-of-ten settlement quantum required')

    @staticmethod
    def _time(value):
        result = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace('Z', '+00:00'))
        utc(result)
        return result

    def _record_snapshot(self, snapshot):
        """Journal structured historical state, not size-limited strategy metadata."""
        identity, payload = snapshot['snapshot_id'], dumps(snapshot)
        previous = self.store.event_payload(identity)
        if previous is not None:
            if previous != payload:
                raise ValueError('event identity reused with a different payload')
            return False
        if (self.store.max_events is not None
                and self.store.db.execute('SELECT count(*) FROM events').fetchone()[0]
                >= self.store.max_events):
            raise ValueError('paper event storage budget exhausted')
        # TODO: Compact repeated historical execution evidence when scaling snapshot retention.
        self.store.db.execute('INSERT INTO events VALUES (?,?)', (identity, payload))
        return True

    def _snapshots(self):
        return [decode(json.loads(payload)) for payload, in self.store.db.execute(
            'SELECT payload FROM events WHERE id GLOB ? ORDER BY rowid', (self.prefix + '*',))]

    def _capture(self, account, observed_at, *, before_official_since=None):
        owners = [owner for owner, in self.store.db.execute(
            'SELECT strategy FROM portfolio_allocations WHERE account=? ORDER BY strategy',
            (self.account_id,))]
        sleeves = {owner: {'cash': self.store.cash(self.account_id, owner, reserve=False),
                           'holdings': self.store.holdings(self.account_id, owner),
                           'capital': self.store.capital_balance(self.account_id, owner)}
                   for owner in owners}
        executions = {order['record'].snapshot.intent.client_order_id: {
            'owner': owner, 'symbol': order['record'].snapshot.intent.instrument_id,
            'side': order['record'].snapshot.intent.side.value,
            'quantity': order['record'].snapshot.cumulative_filled_quantity,
            'fee': order['record'].snapshot.cumulative_fee,
            'notional': order.get('filled_notional', Decimal(0))}
            for owner, order in self.store.account_orders(self.account_id)}
        corporate = list(self.store.db.execute(
            'SELECT strategy,event,payload FROM portfolio_corporate_actions WHERE account=? ORDER BY rowid',
            (self.account_id,)))
        if before_official_since is not None:
            cutoff = self.store.db.execute('SELECT rowid FROM events WHERE id=?',
                                           (before_official_since,)).fetchone()[0]
            own_settlements = set()
            for identity, payload in self.store.db.execute(
                    "SELECT id,payload FROM events WHERE rowid>? AND id GLOB 'economic-charge:*'",
                    (cutoff,)):
                charge = decode(json.loads(payload))
                receipt_id = charge['charge_id'].removeprefix('alpaca-activity:')
                receipt = self.store.db.execute(
                    'SELECT payload FROM financing_receipts WHERE account=? AND id=?',
                    (self.account_id, receipt_id)).fetchone()
                if (charge['account_id'] == self.account_id and charge['source'] == 'BROKER'
                        and charge['charge_id'] == 'alpaca-activity:' + receipt_id
                        and receipt is not None
                        and decode(json.loads(receipt[0])) == charge['evidence']['source']):
                    own_settlements.add(identity)
            retained = []
            for owner, identity, payload in corporate:
                if identity in own_settlements:
                    action = decode(json.loads(payload))
                    sleeves[owner]['cash'] -= action['cash_flow']
                else:
                    retained.append((owner, identity, payload))
            corporate = retained
            original = decode(json.loads(self.store.event_payload(before_official_since)))
            for owner, sleeve in sleeves.items():
                if owner in original['sleeves'] and sleeve['cash'] == original['sleeves'][owner]['cash']:
                    sleeve['cash'] = original['sleeves'][owner]['cash']
        economic_basis = {'sleeves': sleeves, 'executions': executions, 'corporate': corporate}
        marks = {position.instrument_id: position.mark_price for position in account.positions}
        snapshot = {'account_id': self.account_id, 'at': observed_at, 'sleeves': sleeves,
                    'marks': marks, 'executions': executions,
                    'official_equity': getattr(account, 'official_equity', None),
                    'maintenance_margin': getattr(account, 'maintenance_margin', None),
                    'capital_cut': self.store.db.execute(
                        'SELECT coalesce(max(rowid),0) FROM capital_events WHERE account=?',
                        (self.account_id,)).fetchone()[0],
                    'corporate_ids': [(owner, identity) for owner, identity, _ in corporate],
                    'confirmation_cut': self.store.db.execute(
                        'SELECT coalesce(max(rowid),0) FROM portfolio_confirmations WHERE account=?',
                        (self.account_id,)).fetchone()[0],
                    'economic_fingerprint': sha256(dumps(economic_basis).encode()).hexdigest(),
                    'models': {name: self.configuration[name] for name in ('funding', 'borrow')
                               if self.configuration.get(name) is not None}}
        snapshot['snapshot_id'] = self.prefix + observed_at.isoformat()
        return snapshot

    def _historical_basis(self, receipt, kind):
        mapping = self.configuration.get('receipt_mappings', {}).get(receipt['id'])
        if mapping is None or receipt.get('status') != 'executed':
            return None
        effective_at = self._time(mapping['effective_at'])
        if 'charge_id' in mapping:
            payload = self.store.event_payload(_identity(self.account_id, mapping['charge_id']))
            if payload is None:
                return None
            original = decode(json.loads(payload))
            if original['source'] != 'SIMULATED':
                raise ValueError('official liability mapping requires simulated charge')
            if original['charge_kind'] != kind or original['effective_at'] != effective_at:
                raise ValueError('official liability mapping conflicts with simulated obligation')
            weights, evidence = original['owner_weights'], original['evidence']['ownership']
            obligation_id, instrument_id = original['obligation_id'], original['instrument_id']
        else:
            payload = self.store.event_payload(mapping['snapshot_id'])
            if payload is None:
                return None
            snapshot = decode(json.loads(payload))
            if snapshot['account_id'] != self.account_id or snapshot['at'] > effective_at:
                raise ValueError('historical official attribution snapshot conflict')
            instrument_id, obligation_id = mapping['instrument_id'], mapping['obligation_id']
            if kind == 'FINANCING_INTEREST':
                weights = {owner: -basis['cash'] for owner, basis in snapshot['sleeves'].items()
                           if basis['cash'] < 0}
            else:
                weights = {owner: -basis['holdings'].get(instrument_id, Decimal(0))
                           for owner, basis in snapshot['sleeves'].items()
                           if basis['holdings'].get(instrument_id, Decimal(0)) < 0}
            evidence = {'snapshot_id': mapping['snapshot_id'], 'mapping': mapping}
        if not weights:
            return None
        return dict(obligation_id=obligation_id, currency=self.configuration['currency'],
                    instrument_id=instrument_id, effective_at=effective_at,
                    owner_weights=weights, ownership_evidence=evidence,
                    confirmation_evidence={'status': 'executed', 'contract': ACTIVITY_SEMANTICS})

    def _intervals(self, previous, following):
        """Replay proven cumulative executions, refusing unexplained cash/position changes."""
        if (previous['economic_fingerprint'] == following['economic_fingerprint']
                and previous['confirmation_cut'] == following['confirmation_cut']
                and previous.get('capital_cut') == following.get('capital_cut')
                and previous.get('corporate_ids') == following.get('corporate_ids')):
            return [(previous, following)]
        confirmations = [decode(json.loads(payload)) for payload, in self.store.db.execute(
            'SELECT payload FROM portfolio_confirmations WHERE account=? AND rowid>? AND rowid<=? ORDER BY rowid',
            (self.account_id, previous['confirmation_cut'], following['confirmation_cut']))]
        capital = [(rowid, decode(json.loads(payload))) for rowid, payload in self.store.db.execute(
            'SELECT rowid,payload FROM capital_events WHERE account=? AND rowid>? AND rowid<=? ORDER BY rowid',
            (self.account_id, previous.get('capital_cut', following.get('capital_cut', 0)), following.get('capital_cut', 0)))]
        known = {tuple(identity) for identity in previous.get('corporate_ids', following.get('corporate_ids', ()))}
        corporate = [(rowid, owner, decode(json.loads(payload)))
            for rowid, owner, identity, payload in self.store.db.execute(
                'SELECT rowid,strategy,event,payload FROM portfolio_corporate_actions WHERE account=? ORDER BY rowid',
                (self.account_id,))
            if (owner, identity) not in known
            and (owner, identity) in {tuple(item) for item in following.get('corporate_ids', ())}]
        for _, _, action in corporate:
            if 'economic_charge' in action:
                posted = action['economic_charge']['evidence'].get('cash_posted_at')
                if posted is None:
                    return [(previous, following)]
                action['effective_at'] = posted
        if any('effective_at' not in action for _, _, action in corporate):
            return [(previous, following)]
        economic_confirmations = []
        activity_events, fee_events = set(), set()
        cumulative = {identity: dict(value) for identity, value in previous['executions'].items()}
        for event in confirmations:
            baseline = cumulative.get(event.client_order_id, dict(quantity=Decimal(0), fee=Decimal(0), notional=Decimal(0)))
            if (event.cumulative_filled_quantity == baseline['quantity']
                    and event.cumulative_fee == baseline['fee']
                    and (event.cumulative_filled_notional is None
                         or event.cumulative_filled_notional == baseline['notional'])):
                # A durable observation-only ACK must not become a later
                # economic rewind when fill activities precede its receipt.
                continue
            if event.execution_activities:
                quantity, notional = Decimal(0), Decimal(0)
                for activity in sorted(event.execution_activities, key=lambda item: (item.executed_at, item.activity_id)):
                    quantity += activity.quantity
                    notional += activity.notional
                    if quantity <= baseline['quantity']:
                        continue
                    economic_confirmations.append(replace(event,
                        cumulative_filled_quantity=quantity, cumulative_filled_notional=notional,
                        cumulative_fee=baseline['fee'], fill_price=activity.notional / activity.quantity,
                        event_time=activity.executed_at, event_id=event.event_id + ':' + activity.activity_id,
                        execution_activities=()))
                    activity_events.add(economic_confirmations[-1].event_id)
                if event.cumulative_fee != baseline['fee']:
                    economic_confirmations.append(replace(event, fill_price=None, execution_activities=()))
                    fee_events.add(event.event_id)
            else:
                economic_confirmations.append(event)
                if (event.cumulative_filled_quantity == baseline['quantity']
                        and (event.cumulative_filled_notional is None
                             or event.cumulative_filled_notional == baseline['notional'])):
                    fee_events.add(event.event_id)
            cumulative[event.client_order_id] = dict(quantity=event.cumulative_filled_quantity,
                notional=(baseline['notional'] if event.event_id in fee_events and not event.execution_activities
                          else event.cumulative_filled_notional), fee=event.cumulative_fee)
        # Match corporate_action_timeline: effective actions precede same-time fills.
        # Within each journal, preserve its durable posting order.
        timeline = [(event.event_time, 1, index, 'execution', event)
                    for index, event in enumerate(economic_confirmations)]
        timeline += [(self._time(entry['result']['observed_at']), 2, rowid, 'capital', entry)
                     for rowid, entry in capital]
        timeline += [(self._time(action['effective_at']), 0, rowid, 'corporate', (owner, action))
                     for rowid, owner, action in corporate]
        state, orders, segments = deepcopy(previous), deepcopy(previous['executions']), []
        converted_marks = set()
        for at, _, _, kind, event in sorted(timeline, key=lambda item: item[:3]):
            if at < state['at'] or at > following['at']:
                return [(previous, following)]
            if kind != 'execution' and at > state['at']:
                boundary = dict(state, at=at)
                segments.append((deepcopy(state), boundary))
                state = deepcopy(boundary)
            if kind != 'execution':
                if kind == 'capital':
                    result = event['result']
                    for owner, sign, column in ((result['source'], -1, 2),
                                                (result['destination'], 1, 1)):
                        if owner is None:
                            continue
                        if owner not in state['sleeves']:
                            return [(previous, following)]
                        sleeve = state['sleeves'][owner]
                        balances = list(sleeve['capital'])
                        balances[0] += sign * result['released_budget']
                        balances[column] += result['applied']
                        if event['operation']['kind'] == 'RELEASE':
                            balances[3] = True
                        sleeve['capital'] = tuple(balances)
                        sleeve['cash'] += sign * result['applied']
                else:
                    owner, action = event
                    if owner not in state['sleeves']:
                        return [(previous, following)]
                    sleeve, symbol = state['sleeves'][owner], action['symbol']
                    sleeve['holdings'][symbol] = sleeve['holdings'].get(symbol, Decimal(0)) * action['quantity_ratio']
                    sleeve['cash'] += action['cash_flow']
                    for allocation in action.get('allocations', ()):
                        child = allocation['symbol']
                        sleeve['holdings'][child] = sleeve['holdings'].get(child, Decimal(0)) + allocation['quantity']
                        state['marks'].pop(child, None)
                    # The mark is shared across owners: convert once per action terms.
                    converted = (at, symbol, action['id'])
                    if converted not in converted_marks:
                        if symbol in state['marks']:
                            if action['basis_ratio'] == 1:
                                state['marks'][symbol] /= action['quantity_ratio']
                            else:
                                del state['marks'][symbol]
                        converted_marks.add(converted)
                state['snapshot_id'] = 'financing-replay:' + sha256(dumps([
                    previous['snapshot_id'], following['snapshot_id'], kind, event]).encode()).hexdigest()
                continue
            identity = event.client_order_id
            if identity not in following['executions']:
                return [(previous, following)]
            final = following['executions'][identity]
            baseline = orders.get(identity, dict(final, quantity=Decimal(0), fee=Decimal(0), notional=Decimal(0)))
            fee_only = event.event_id in fee_events
            quantity = Decimal(0) if fee_only else event.cumulative_filled_quantity - baseline['quantity']
            fee = (Decimal(0) if event.event_id in activity_events
                   else event.cumulative_fee - baseline['fee'])
            notional = (baseline['notional'] if fee_only else
                        event.cumulative_filled_notional if event.cumulative_filled_notional is not None
                        else baseline['notional'] + quantity * (event.fill_price or Decimal(0)))
            cash_delta = notional - baseline['notional']
            if quantity == 0 and fee == 0 and cash_delta == 0:
                continue
            if (event.event_time < state['at'] or event.event_time > following['at']
                    or quantity < 0 or (quantity and event.fill_price is None
                                        and event.cumulative_filled_notional is None)):
                return [(previous, following)]
            if event.event_time > state['at']:
                boundary = dict(state, at=event.event_time)
                segments.append((deepcopy(state), boundary))
                state = deepcopy(boundary)
            owner, symbol = final['owner'], final['symbol']
            if owner not in state['sleeves']:
                return [(previous, following)]
            sleeve = state['sleeves'][owner]
            buy = final['side'] == 'BUY'
            sleeve['cash'] += (-cash_delta if buy else cash_delta) - fee
            sleeve['holdings'][symbol] = sleeve['holdings'].get(symbol, Decimal(0)) + (quantity if buy else -quantity)
            orders[identity] = dict(final, quantity=baseline['quantity'] + quantity,
                                    fee=baseline['fee'] + fee, notional=notional)
            if event.fill_price is not None and not fee_only:
                state['marks'][symbol] = event.fill_price
            state['snapshot_id'] = 'financing-replay:' + sha256(dumps([
                previous['snapshot_id'], following['snapshot_id'], event.event_id]).encode()).hexdigest()
            state['execution_evidence'] = event.event_id
        # Canonical zero positions may be retained by one projection and omitted
        # by another; compare the signed economic quantities, not dictionary shape.
        def economic(sleeves):
            return {owner: dict(basis, holdings={symbol: qty for symbol, qty in basis['holdings'].items() if qty})
                    for owner, basis in sleeves.items()}
        def economic_executions(executions):
            return {identity: value for identity, value in executions.items()
                    if any(value[field] for field in ('quantity', 'fee', 'notional'))}
        if (dumps(economic(state['sleeves'])) != dumps(economic(following['sleeves']))
                or dumps(economic_executions(orders)) != dumps(economic_executions(following['executions']))):
            # Missing historical economics remain pending; current balances are not evidence.
            return [(previous, following)]
        if state['at'] < following['at']:
            segments.append((state, dict(state, at=following['at'])))
        with self.store.transaction():
            for first, _ in segments:
                if first['snapshot_id'].startswith('financing-replay:'):
                    self._record_snapshot(first)
        return segments

    def tick(self, account, observed_at):
        utc(observed_at)
        if account.account_id != self.account_id:
            raise ValueError('financing account conflict')
        latest = self.store.db.execute(
            'SELECT e.payload FROM financing_observations o JOIN events e ON e.id=o.id '
            'WHERE o.account=? ORDER BY o.sequence DESC LIMIT 1', (self.account_id,)).fetchone()
        previous_snapshot = decode(json.loads(latest[0])) if latest else None
        current = self._capture(account, observed_at)
        if previous_snapshot and observed_at < previous_snapshot['at']:
            raise ValueError('financing observation time regressed')
        current['previous_snapshot_id'] = (previous_snapshot['previous_snapshot_id']
            if previous_snapshot and previous_snapshot['at'] == observed_at
            else previous_snapshot['snapshot_id'] if previous_snapshot else None)
        if previous_snapshot and previous_snapshot['at'] == observed_at:
            restored = self._capture(account, observed_at,
                                     before_official_since=previous_snapshot['snapshot_id'])
            restored['previous_snapshot_id'] = current['previous_snapshot_id']
            for field in ('capital_cut', 'corporate_ids'):
                if field not in previous_snapshot:
                    restored.pop(field)
            if dumps(restored) == dumps(previous_snapshot):
                current = previous_snapshot
        with self.store.transaction():
            self._record_snapshot(current)
            self.store.db.execute('INSERT OR IGNORE INTO financing_observations(account,id,previous,done) '
                'VALUES (?,?,?,?)', (self.account_id, current['snapshot_id'],
                                    current['previous_snapshot_id'], int(current['previous_snapshot_id'] is None)))
        pending, simulated = [], []
        unresolved = self.store.db.execute(
            'SELECT o.id,p.payload,n.payload FROM financing_observations o '
            'JOIN events p ON p.id=o.previous JOIN events n ON n.id=o.id '
            'WHERE o.account=? AND o.done=0 ORDER BY o.sequence', (self.account_id,)).fetchall()
        intervals = []
        for observation_id, prior_payload, next_payload in unresolved:
            intervals.extend((observation_id, first, last) for first, last in self._intervals(
                decode(json.loads(prior_payload)), decode(json.loads(next_payload))))
        blocked_observations = set()
        for observation_id, previous, following in intervals:
            start, end = previous['at'], following['at']
            interval = sha256(dumps([self.account_id, start, end]).encode()).hexdigest()
            done_key = 'financing-accrued:' + interval
            if self.store.event_payload(done_key) is not None:
                continue
            if previous['economic_fingerprint'] != following['economic_fingerprint']:
                reason = {'start': start, 'end': end,
                          'reason': 'HISTORICAL_EXECUTION_OR_CAPITAL_BOUNDARY_REQUIRED',
                          'previous': previous['snapshot_id'], 'following': following['snapshot_id']}
                with self.store.transaction():
                    self.store.record_metadata('financing-pending:' + interval, reason)
                pending.append(reason)
                blocked_observations.add(observation_id)
                continue
            groups, mark_evidence, missing_marks = {}, {}, []
            for owner, basis in previous['sleeves'].items():
                if basis['cash'] < 0 and 'funding' in previous['models']:
                    groups.setdefault(('funding', 'ACCOUNT'), {})[owner] = -basis['cash']
                if 'borrow' in previous['models']:
                    for symbol, quantity in basis['holdings'].items():
                        if quantity < 0:
                            mark = previous['marks'].get(symbol)
                            if mark is None:
                                supplied = self.configuration.get('historical_marks', {}).get(
                                    previous['snapshot_id'], {}).get(symbol)
                                if supplied is None:
                                    missing_marks.append(symbol)
                                    continue
                                if (self._time(supplied['observed_at']) != previous['at']
                                        or not supplied['source']):
                                    raise ValueError('original snapshot-time mark evidence required')
                                mark = Decimal(str(supplied['price']))
                                if not mark.is_finite() or mark <= 0:
                                    raise ValueError('positive historical borrow mark required')
                                mark_evidence[symbol] = dict(supplied)
                            groups.setdefault(('borrow', symbol), {})[owner] = -quantity * mark
            if missing_marks:
                reason = dict(start=start, end=end, instruments=sorted(set(missing_marks)),
                    snapshot_id=previous['snapshot_id'], reason='HISTORICAL_BORROW_MARK_REQUIRED')
                with self.store.transaction():
                    self.store.record_metadata('financing-pending-mark:' + interval, reason)
                pending.append(reason)
                blocked_observations.add(observation_id)
                continue
            for (name, symbol), weights in groups.items():
                model = previous['models'][name]
                identity = 'scheduled:' + interval + ':' + name + ':' + symbol
                saved = self.store.event_payload(_identity(self.account_id, identity))
                if saved is not None:
                    continue
                row = self.store.db.execute('SELECT payload FROM financing_rounding '
                    'WHERE account=? AND model=? AND symbol=?', (self.account_id, name, symbol)).fetchone()
                prior = decode(json.loads(row[0])) if row else None
                carry = [0, 1]
                if prior is not None and prior['effective_at'] == start and prior['owner_weights'] == weights:
                    carry = prior['evidence']['accrual']['rounding_residual']
                elif prior is not None and prior['evidence']['accrual']['rounding_residual'][0]:
                    residual = {'reason': 'TERMINAL_OWNER_ROUNDING_RESIDUAL',
                                'charge_id': prior['charge_id'], 'owner_weights': prior['owner_weights'],
                                'residual': prior['evidence']['accrual']['rounding_residual']}
                    with self.store.transaction():
                        self.store.record_metadata('financing-residual:' + prior['journal_id'], residual)
                    pending.append(residual)
                self.charges.schedule(schedule_id=identity, account_id=self.account_id,
                    charge_id=identity, obligation_id=identity,
                    kind='FINANCING_INTEREST' if name == 'funding' else 'BORROW_FEE',
                    principal=sum(weights.values(), Decimal(0)), annual_rate=Decimal(str(model['annual_rate'])),
                    rounding_carry=carry,
                    start=start, end=end, day_count=model['day_count'],
                    settlement_quantum=Decimal(str(model['settlement_quantum'])),
                    currency=self.configuration['currency'], instrument_id=symbol, owner_weights=weights,
                    evidence={'source': 'CONFIGURED_PREVIOUS_OBSERVATION_CONSTANT_PRINCIPAL_MODEL',
                              'ownership': {'snapshot_id': previous['snapshot_id']},
                              'principal': {'snapshot_id': previous['snapshot_id'], 'model': name,
                                            'mark_model': 'PREVIOUS_OBSERVED_MARK_CONSTANT',
                                            'historical_mark': mark_evidence.get(symbol)},
                              'rate': model['rate_evidence']})
            accrued = self.charges.tick(self.account_id, through=end)
            simulated.extend(accrued)
            with self.store.transaction():
                for event in accrued:
                    name = 'funding' if event['charge_kind'] == 'FINANCING_INTEREST' else 'borrow'
                    self.store.db.execute('INSERT INTO financing_rounding VALUES (?,?,?,?) '
                        'ON CONFLICT(account,model,symbol) DO UPDATE SET payload=excluded.payload',
                        (self.account_id, name, event['instrument_id'], dumps(event)))
                self.store.record_metadata(done_key, {'start': start, 'end': end})
        with self.store.transaction():
            for observation_id, _, _ in unresolved:
                if observation_id not in blocked_observations:
                    self.store.db.execute('UPDATE financing_observations SET done=1 WHERE id=?', (observation_id,))
        simulated.extend(self.charges.tick(self.account_id, through=observed_at))
        official = self.collector.tick(through=observed_at)
        return dict(official, simulated=simulated, pending_intervals=tuple(pending),
                    snapshot_id=current['snapshot_id'])
