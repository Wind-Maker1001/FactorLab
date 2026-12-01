"""Explicit economic obligations in the existing portfolio event journal."""
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from fractions import Fraction
import json

from .capital_apportionment import apportion
from .contracts import decimal_value, utc
from .portfolio_accounting import ResearchAdjustment
from .storage import decode, dumps


KINDS = frozenset(('FINANCING_INTEREST', 'BORROW_FEE', 'SHORT_DIVIDEND'))
SOURCES = frozenset(('BROKER', 'SIMULATED'))
EVENT_KIND = 'ECONOMIC_CHARGE_RECORDED'


def _identity(account_id, charge_id):
    return 'economic-charge:' + sha256(dumps([account_id, charge_id]).encode()).hexdigest()


def reduce_economic_charge(db, event):
    """Restore original cash allocation; never recompute historical ownership."""
    payload = dumps(event)
    previous = db.execute('SELECT payload FROM events WHERE id=?', (event['journal_id'],)).fetchone()
    if previous is not None and previous[0] != payload:
        raise ValueError('economic charge journal conflict')
    if previous is None:
        db.execute('INSERT INTO events VALUES (?,?)', (event['journal_id'], payload))
    if event['source'] != 'BROKER':
        return
    for owner, amount in event['allocations']:
        action = dict(id=event['journal_id'], symbol=event['instrument_id'],
                      quantity_ratio=Decimal(1), basis_ratio=Decimal(1),
                      cash_flow=amount.copy_negate(), effective_at=event['effective_at'],
                      economic_charge=event)
        payload = dumps(action)
        existing = db.execute(
            'SELECT payload FROM portfolio_corporate_actions WHERE account=? AND strategy=? AND event=?',
            (event['account_id'], owner, event['journal_id'])).fetchone()
        if existing is not None:
            if existing[0] != payload:
                raise ValueError('economic charge cash projection conflict')
            continue
        db.execute('INSERT INTO portfolio_corporate_actions VALUES (?,?,?,?)',
                   (event['account_id'], owner, event['journal_id'], payload))


class EconomicCharges:
    """Caller-supplied costs and evidenced event-time attribution, without rate inference.

    An obligation ID identifies one economic liability across its simulated and
    broker versions. A broker record replaces the entire matching simulated
    obligation, even when actual amount or owner allocation differs. Partial
    settlements must use distinct obligation IDs for each settled portion.
    Amounts and attribution weights are explicit positive settlement-currency
    decimals. Evidence must identify both the source record/model and the
    event-time ownership basis; current holdings are never consulted.
    """

    def __init__(self, store, *, event_writer=None):
        self.store = store
        self.event_writer = event_writer
        store.db.execute('CREATE TABLE IF NOT EXISTS economic_schedule_pending ('
                         'id TEXT PRIMARY KEY, account TEXT NOT NULL, due TEXT NOT NULL)')
        store.db.execute('CREATE INDEX IF NOT EXISTS economic_schedule_due '
                         'ON economic_schedule_pending(account,due)')

    def events(self, account_id):
        """Return original admitted charges in journal order."""
        result = []
        for payload, in self.store.db.execute("SELECT payload FROM events WHERE id GLOB 'economic-charge:*' ORDER BY rowid"):
            event = decode(json.loads(payload))
            if (isinstance(event, dict) and event.get('kind') == EVENT_KIND
                    and event['account_id'] == account_id):
                result.append(event)
        return tuple(result)

    def record(self, *, account_id, charge_id, obligation_id, kind, source, amount,
               currency, instrument_id, effective_at, owner_weights, attribution_at, evidence):
        """Atomically journal a cost and, for BROKER, debit original owners once.

        attribution_at must equal the liability's effective time. Evidence keys
        source and ownership contain caller-verifiable receipt/model and
        historical allocation provenance respectively. A reused charge identity
        must have exactly the same inputs, including evidence and weights.
        """
        if kind not in KINDS or source not in SOURCES:
            raise ValueError('explicit economic charge kind and source required')
        if not all((account_id, charge_id, obligation_id, currency, instrument_id)):
            raise ValueError('identified economic obligation required')
        decimal_value(amount, 'charge amount')
        if amount < 0:
            raise ValueError('nonnegative charge amount required')
        utc(effective_at)
        utc(attribution_at)
        if attribution_at != effective_at:
            raise ValueError('event-time ownership attribution required')
        if not evidence.get('source') or not evidence.get('ownership'):
            raise ValueError('source and historical ownership evidence required')
        if not owner_weights or any(not owner for owner in owner_weights):
            raise ValueError('identified charge owners required')
        for weight in owner_weights.values():
            decimal_value(weight, 'ownership weight', positive=True)
        journal_id = _identity(account_id, charge_id)
        event = dict(kind=EVENT_KIND, account_id=account_id, charge_id=charge_id,
                     obligation_id=obligation_id, charge_kind=kind, source=source,
                     amount=amount, currency=currency, instrument_id=instrument_id,
                     effective_at=effective_at, attribution_at=attribution_at,
                     owner_weights=dict(owner_weights), evidence=evidence,
                     journal_id=journal_id,
                     allocations=[list(item) for item in apportion(amount, owner_weights)])
        if self.event_writer is not None:
            self.event_writer.resume()
        with self.store.transaction():
            prior = self.store.event_payload(journal_id)
            if prior is not None:
                if prior != dumps(event):
                    raise ValueError('economic charge identity conflict')
                return decode(json.loads(prior))
            account = self.store.db.execute(
                'SELECT currency FROM capital_accounts WHERE account=?', (account_id,)).fetchone()
            if account is None or account[0] != currency:
                raise ValueError('charge must use the configured account settlement currency')
            for owner in owner_weights:
                if self.store.allocation_basis(account_id, owner) is None:
                    raise ValueError('charge owner requires original instance allocation')
            for previous in self.events(account_id):
                if previous['obligation_id'] != obligation_id:
                    continue
                if previous['source'] == source:
                    raise ValueError('economic obligation already has this source')
                if any(previous[key] != event[key] for key in
                       ('currency', 'instrument_id', 'charge_kind', 'effective_at')):
                    raise ValueError('economic obligation matching conflict')
            if self.event_writer is None:
                self.store.record_metadata(journal_id, event)
                reduce_economic_charge(self.store.db, event)
        if self.event_writer is not None:
            self.event_writer.submit(event, committed_at=datetime.now(timezone.utc).isoformat())
        return event

    def accrue(self, *, account_id, charge_id, obligation_id, kind, principal,
               annual_rate, start, end, day_count, settlement_quantum, currency,
               instrument_id, owner_weights, evidence, rounding_carry=None):
        """Accrue an explicit constant-principal/rate interval, rounded half-even.

        ACT/360 and ACT/365F use actual elapsed UTC microseconds. Split intervals
        at every principal, rate or owner change. Evidence additionally requires
        rate and principal provenance; no market rate is inferred. Settlement
        quantum is a caller-supplied power of ten, not an assumed broker rule.
        """
        if kind not in ('FINANCING_INTEREST', 'BORROW_FEE'):
            raise ValueError('interest or borrow fee accrual required')
        utc(start)
        utc(end)
        if start >= end or day_count not in ('ACT/360', 'ACT/365F'):
            raise ValueError('positive actual interval and explicit day count required')
        decimal_value(principal, 'accrual principal', positive=True)
        decimal_value(annual_rate, 'annual rate')
        if annual_rate < 0:
            raise ValueError('nonnegative annual rate required')
        decimal_value(settlement_quantum, 'settlement quantum', positive=True)
        if settlement_quantum.normalize().as_tuple().digits != (1,):
            raise ValueError('power-of-ten settlement quantum required')
        if not evidence.get('rate') or not evidence.get('principal'):
            raise ValueError('explicit rate and principal provenance required')
        elapsed = end - start
        microseconds = ((elapsed.days * 86400 + elapsed.seconds) * 1000000
                        + elapsed.microseconds)
        days = 360 if day_count == 'ACT/360' else 365
        carry = Fraction(0) if rounding_carry is None else Fraction(*rounding_carry)
        exact = (Fraction(principal) * Fraction(annual_rate) * microseconds
                 / (days * 86400 * 1000000) + carry)
        units = round(exact / Fraction(settlement_quantum))
        residual = exact - units * Fraction(settlement_quantum)
        exponent = settlement_quantum.normalize().as_tuple().exponent
        amount = Decimal((0, tuple(map(int, str(units))), exponent))
        accrual = dict(principal=principal, annual_rate=annual_rate, start=start, end=end,
                       day_count=day_count, settlement_quantum=settlement_quantum,
                       rounding='HALF_EVEN',
                       rounding_carry=[carry.numerator, carry.denominator],
                       rounding_residual=[residual.numerator, residual.denominator])
        return self.record(account_id=account_id, charge_id=charge_id,
            obligation_id=obligation_id, kind=kind, source='SIMULATED', amount=amount,
            currency=currency, instrument_id=instrument_id, effective_at=end,
            owner_weights=owner_weights, attribution_at=end,
            evidence=dict(evidence, accrual=accrual))

    def schedule(self, *, schedule_id, **terms):
        """Persist one historical constant-basis interval before its due tick.

        Supply accrue's exact terms, including immutable rate/principal/ownership
        provenance. Changes in any basis require separate intervals and IDs.
        Scheduling never debits cash or consults current positions.
        """
        if not schedule_id:
            raise ValueError('identified accrual schedule required')
        utc(terms['start'])
        utc(terms['end'])
        if terms['start'] >= terms['end']:
            raise ValueError('positive accrual interval required')
        for name in ('source', 'ownership', 'rate', 'principal'):
            if not terms['evidence'].get(name):
                raise ValueError('historical accrual provenance required: ' + name)
        key = 'economic-schedule:' + sha256(dumps([
            terms['account_id'], schedule_id]).encode()).hexdigest()
        with self.store.transaction():
            self.store.record_metadata(key, dict(schedule_id=schedule_id, terms=terms))
            if self.store.event_payload(_identity(terms['account_id'], terms['charge_id'])) is None:
                self.store.db.execute('INSERT OR IGNORE INTO economic_schedule_pending VALUES (?,?,?)',
                    (key, terms['account_id'], terms['end'].isoformat()))
        return key

    def tick(self, account_id, *, through):
        """Accrue all persisted due intervals; charge identities are restart cursors."""
        utc(through)
        schedules = [(key, decode(json.loads(payload))) for key, payload in self.store.db.execute(
            'SELECT p.id,e.payload FROM economic_schedule_pending p JOIN events e ON e.id=p.id '
            'WHERE p.account=? AND p.due<=? ORDER BY p.due', (account_id, through.isoformat()))]
        result = []
        for key, schedule in schedules:
            terms = schedule['terms']
            if terms['account_id'] == account_id and terms['end'] <= through:
                existing = self.store.event_payload(_identity(account_id, terms['charge_id']))
                result.append(decode(json.loads(existing)) if existing is not None else self.accrue(**terms))
                with self.store.transaction():
                    self.store.db.execute('DELETE FROM economic_schedule_pending WHERE id=?', (key,))
        return tuple(result)

    def adjustments(self, account_id, owner, *, currency='USD', through=None, cash_as_of=None):
        """Outstanding simulated negative assets, never spendable instance cash.

        cash_as_of keeps liabilities outstanding until the broker settlement was
        posted, even when the settlement's economic effective date is earlier.
        Historical callers must supply cash reconstructed to the same timestamp.
        """
        if through is not None:
            utc(through)
        if cash_as_of is not None:
            utc(cash_as_of)
        events = [event for event in self.events(account_id)
                  if through is None or event['effective_at'] <= through]
        actual = set()
        for event in events:
            if event['source'] != 'BROKER':
                continue
            if cash_as_of is not None:
                posted = event['evidence'].get('cash_posted_at')
                if posted is None:
                    raise ValueError('historical economic settlement posting time required')
                if posted > cash_as_of:
                    continue
            actual.add(event['obligation_id'])
        result = []
        for event in events:
            if (event['source'] != 'SIMULATED' or event['obligation_id'] in actual
                    or event['currency'] != currency):
                continue
            if currency != 'USD':
                raise ValueError('ResearchAdjustment requires explicit USD conversion')
            for allocated_owner, amount in event['allocations']:
                if allocated_owner == owner:
                    result.append(ResearchAdjustment(event['journal_id'],
                                  'SIMULATED_' + event['charge_kind'], amount.copy_negate()))
        return tuple(result)
