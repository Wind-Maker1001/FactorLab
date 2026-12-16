"""Offline order boundary. A recorded attempt is not proof of delivery."""
import json
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from uuid import uuid4

from fl2.usdm import Futures
from fl2.execution import FillConflict, _same_fill, send_order
from unknown_audit import _scope, inspect_unknown


def _equal_scalar_fills(actual, expected):
    """Prove canonical equality for flat execution rows; defer other cases to JSON."""
    if type(actual) is not dict or len(actual) != len(expected):
        return False
    for fid, row in actual.items():
        if type(fid) is not str or type(row) is not dict:
            return False
        local = expected.get(fid)
        if local is None or len(row) != len(local):
            return False
        for key, value in row.items():
            if type(key) is not str or key not in local:
                return False
            other = local[key]
            if type(value) is not type(other) or type(value) not in (str, int, type(None)) or value != other:
                return False
    return True


def _submissions(db, oid):
    for body, in db.execute(
            "SELECT json_extract(body,'$.submission') FROM reports WHERE json_extract(body,'$.kind')='accept' "
            "AND json_extract(body,'$.oid')=? AND json_extract(body,'$.submission.attempt') IS NOT NULL", (oid,)):
        yield json.loads(body)


def _accepted_lots(proof):
    # Verified exchanges are journalled even on older ledgers. The final
    # response covers the POST and is monotone within the validated chain.
    row = proof['exchanges'][-1]['body']
    attempt = proof['attempt']
    if attempt['venue'] == 'alpaca':
        return int(Decimal(row['filled_qty']))
    return int(Decimal(row['executedQty']) / Decimal(attempt['lot_size']))


class SyntheticOrders:
    def __init__(self, asset, transport, clock_ns, *, shared_utc=False):
        """Enable shared_utc only for Unix UTC deadlines in whole seconds and a
        corresponding Unix UTC clock in nanoseconds. Independent clocks date
        attempts but never advance logical deadlines.
        """
        self.shared_utc = shared_utc
        self.asset = asset
        venue = {'stock': 'alpaca', 'perp': 'usdm'}[asset]
        scope = _scope(transport.scope)
        if not scope or scope[0] != venue:
            raise ValueError('invalid synthetic transport scope')
        self.scope = MappingProxyType(dict(zip(('venue','environment','account'), scope)))
        self._transport = transport
        self._clock = clock_ns
        self.results = {}
        self.history_results = {}
        self._decoded_events = {}
        self._wallet = None

    def wallet_observation(self, portfolio):
        if self._wallet is None:
            return None
        account, generation, data = self._wallet
        venue = portfolio.venue
        if (account is portfolio.account and generation == self.generation and venue.online
                and data['time'] == account.time == venue.time
                and data['cursor'] == account.remote_cursor == venue.report_tail
                and data['through'] == self._through(venue.db) and account.cash == Decimal(data['local'])):
            return data.copy()

    @property
    def generation(self):
        # The transport advances this on every reconnect, including between polls.
        self._check()
        return self._transport.generation

    def _check(self):
        if _scope(self._transport.scope) != _scope(self.scope):
            raise ValueError('transport scope changed')

    def _now_ns(self):
        self._check()
        now = self._clock()
        if type(now) is not int:
            raise ValueError('integer attempt clock required')
        return now

    def deadline_time(self, logical, attempt=None):
        if not self.shared_utc:
            return logical
        ns = self._now_ns() if attempt is None else attempt['attempt_ns']
        return max(logical, ns // 1_000_000_000)

    def attempt(self, oid, order):
        return dict(self.scope, oid=oid, symbol=order['symbol'], attempt_ns=self._now_ns(),
                    lot_size='1' if self.asset=='stock' else str(Futures.unit),
                    **{key:order[key] for key in ('qty','limit','tif','reduce_only')})

    def send(self, venue, attempt):
        self._check()
        ack = send_order(attempt['oid'], attempt, self._transport.send, dict(attempt))
        if ack is not None:
            with venue.db:
                self._record(venue, ack, attempt, ('accept', 'not_accepted'))

    def cancel_request(self, oid, order):
        self._check()
        return dict(self.scope, oid=oid, symbol=order['symbol'], remote=order['remote'],
                    cancel_id=uuid4().hex)

    @staticmethod
    def _final(row):
        # The venue guarantees coverage of all executions, including unpublished fills.
        return row.get('authoritative') is True and row.get('final_cumulative') is True

    def _terminal_status(self, venue, order, request, row, refresh, generation, journal):
        if not self._final(row):
            return 'unverified'
        identity = dict(self.scope, **{k: request[k] for k in ('oid', 'symbol', 'remote')})
        tail = venue.report_tail
        history = self._history(identity)
        if generation != self.generation or tail != venue.report_tail:
            return 'unavailable'
        oid = request['oid']
        posted = {}
        if history is not None and self._prefix(journal, {oid: history}, posted):
            self._remember(venue.db, journal, {oid: order}, {oid: history}, {oid}, posted,
                           self._pins(venue.db))
            # Reconciliation can consume a concurrent push before the direct reply.
            if type(row.get('cumulative')) is int and self._covers(history, row['cumulative']):
                self._retain(venue.db, [dict(row, delivery=0, verified_cancel=True)])
        pending = refresh()
        if pending is None or generation != self.generation:
            return 'unavailable'
        current = pending.get(request['oid'])
        if (not current or current['status'] != 'LIVE'
                or current.get('cancel_id') != request.get('cancel_id')
                or current['symbol'] != request['symbol'] or current['remote'] != request['remote']):
            return 'inactive'
        total = row.get('cumulative')
        filled = current['filled']
        if type(total) is not int or not filled <= total <= filled + abs(current['qty']):
            return 'conflict'

        if history is None:
            return 'unavailable'
        if not self._prefix(journal, {request['oid']: history}, {}) or not self._covers(history, total):
            return 'conflict'

    @staticmethod
    def _retain(db, rows, cursor=0, *, collisions=(), witnessed=()):
        with db:
            db.executemany('INSERT OR IGNORE INTO rejection_cut VALUES (?,?)',
                           ((row['delivery'], cursor) for row in rows if 'delivery' in row))
            db.executemany('INSERT OR IGNORE INTO disputed(delivery,body,done) VALUES (?,?,?)',
                           ((row.get('delivery', 0), json.dumps(row, sort_keys=True),
                             int(row['kind'] not in ('fill', 'terminal'))) for row in rows))

            if collisions:
                db.executemany('INSERT INTO collisions VALUES (?,?,?) ON CONFLICT(delivery,body) '
                               'DO UPDATE SET witnessed=max(witnessed,excluded.witnessed)',
                               ((row['delivery'], json.dumps(row, sort_keys=True), row['fid'] in witnessed)
                                for row in rows if row['kind'] == 'fill' and row['fid'] in collisions))

    @staticmethod
    def _booked(journal, fid):
        saved = journal.execute("SELECT body FROM events WHERE json_extract(body,'$.kind')='fill' "
                                "AND json_extract(body,'$.fid')=?", (fid,)).fetchone()
        return json.loads(saved[0]) if saved else None

    @classmethod
    def _collisions(cls, journal, rows):
        # Projection stops at the first exception; arbitration covers the whole page.
        first = {}
        conflicts = set()
        for row in rows:
            if row['kind'] != 'fill':
                continue
            fid = row['fid']
            if fid not in first:
                first[fid] = cls._booked(journal, fid) or row
            if not _same_fill(first[fid], row):
                conflicts.add(fid)
        return conflicts

    def _direct_terminal(self, venue, order, request, row, refresh, generation, journal):
        if any(type(row.get(k)) is not type(v) or row[k] != v for k, v in request.items() if k != 'cancel_id'):
            raise ValueError('wrong cancellation terminal identity')
        if row.get('cancel_id', request['cancel_id']) != request['cancel_id']:
            raise ValueError('wrong cancellation attempt')
        response = dict(row, cancel_id=request['cancel_id'])
        status = self._terminal_status(venue, order, request, response, refresh, generation, journal)
        if status:
            if status in ('unavailable', 'conflict'):
                self._retain(venue.db, [response])
            return status
        if not refresh((request, response, generation)):
            return 'unavailable'

    def cancel(self, venue, request, refresh, journal, order):
        self._check()
        generation = self.generation
        reply = self._transport.cancel(dict(request))
        if reply is not None:
            if reply.get('kind') == 'terminal':
                status = self._direct_terminal(venue, order, request, reply, refresh, generation, journal)
                if status in ('inactive', 'unavailable'):
                    return
                if status:
                    raise ValueError(f'{status} cancellation terminal')
                return
            with venue.db:
                self._record(venue, reply, request, ('terminal', 'cancel_rejected'))

    def recover_cancel(self, venue, oid, order, refresh, journal):
        generation = self.generation
        self._check()
        request = dict(self.scope, oid=oid, symbol=order['symbol'], remote=order['remote'],
                       cancel_id=order['cancel_id'])
        try:
            row = self._transport.query_cancel(dict(request))
        except (TimeoutError, ConnectionError):
            return 'unavailable'
        self._check()
        if any(type(row.get(k)) is not type(v) or row[k] != v for k, v in request.items()):
            raise ValueError('wrong cancellation query identity')
        kind = row['kind']
        if kind in ('live', 'partial', 'not_found', 'pending'):
            return kind
        if row.get('authoritative') is not True:
            return 'unverified'
        if kind == 'terminal':
            return self._direct_terminal(venue, order, request, row, refresh, generation, journal) or 'terminal'
        if kind == 'cancel_not_accepted' and not (row.get('accepted') is False and
                                                  row.get('will_execute') is False):
            return 'unverified'
        with venue.db:
            self._record(venue, row, request, ('terminal', 'cancel_rejected', 'cancel_not_accepted'))
        return kind

    def _history(self, identity):
        # The query carries no proposed execution IDs, ranks or economics.
        query = getattr(self._transport, 'query_fills', None)
        if query is None:
            return None
        request = dict(identity, challenge=uuid4().hex)
        def matches(row, expected):
            return all(type(row.get(k)) is type(v) and row[k] == v for k, v in expected.items())
        history = {}
        pages = None
        try:
            result = query(dict(request))
            if result is None:
                return None
            for index, page in enumerate(result, 1):
                if index == 1:
                    pages = page.get('pages')
                if (type(pages) is not int or index > pages or not isinstance(page.get('fills'), list)
                        or not matches(page, dict(request, authoritative=True, complete=True, page=index, pages=pages))):
                    return None
                for row in page['fills']:
                    fid = row.get('fid')
                    if (not matches(row, identity) or row.get('kind') != 'fill' or not isinstance(fid, str)
                            or not fid or type(row.get('allocation_seq')) is not int
                            or type(row.get('qty')) is not int or not row['qty']
                            or not {'price', 'fee', 'qty', 'executed_at', 'settle_at'} <= row.keys()):
                        return None
                    if fid in history:
                        if not _same_fill(history[fid], row):
                            return None
                    elif row['allocation_seq'] != len(history) + 1:
                        return None
                    history[fid] = dict(row)
        except (ConnectionError, TimeoutError, InvalidOperation):
            return None
        return history if pages is not None and index == pages else None

    @staticmethod
    def _covers(history, total):
        # Only a complete authoritative page set can attest an empty execution history.
        return history is not None and total == sum(abs(x['qty']) for x in history.values())

    @classmethod
    def _proven(cls, event, histories, posted):
        oid = event['oid']
        history = histories[oid]
        if event['kind'] == 'terminal':
            return cls._covers(history, event['cumulative'])
        fact = history and history.get(event['fid'])
        try:
            if not fact or fact['remote'] != event['remote'] or not _same_fill(fact, event):
                return False
        except InvalidOperation:
            return False
        posted[oid] = posted.get(oid, 0) + 1
        return posted[oid] == fact['allocation_seq']

    @classmethod
    def _prefix(cls, journal, histories, posted, ended=None):
        for oid in histories:
            for raw, in journal.execute("SELECT body FROM events WHERE json_extract(body,'$.oid')=? "
                                        "AND json_extract(body,'$.kind') IN ('fill','terminal') ORDER BY seq", (oid,)):
                event = json.loads(raw)
                if not cls._proven(event, histories, posted):
                    return False
                if ended is not None and event['kind'] == 'terminal':
                    ended.add(oid)
        return True

    @staticmethod
    def _pins(db):
        return [(oid, fid, json.loads(raw)) for oid, fid, raw in db.execute(
            'SELECT oid,fid,body FROM outstanding_fills')]

    @classmethod
    def _remember(cls, db, journal, pending, histories, verified, posted, pins, projected=None):
        # Only the durable Pool prefix counts here. Projection can still roll back.
        owners = {}
        for oid, fid, saved in pins:
            owners[fid] = oid
            if oid in verified:
                fact = histories[oid].get(fid)
                if not fact or saved['remote'] != fact['remote'] or not _same_fill(saved, fact):
                    verified.remove(oid)
        outstanding = set(owners.values())
        claims = {}
        ambiguous = set()
        for oid, history in histories.items():
            for fid in history or ():
                if fid in claims:
                    ambiguous.add(fid)
                claims[fid] = oid
        additions = []
        for oid in tuple(verified):
            history = histories[oid]
            order = (projected or {}).get(oid, pending.get(oid))
            if not order:
                continue
            remaining = abs(order['qty'])
            for fid, fact in history.items():
                if fact['allocation_seq'] <= posted.get(oid, 0):
                    continue
                remaining -= abs(fact['qty'])
                if (fid in ambiguous or owners.get(fid, oid) != oid or remaining < 0
                        or fact['symbol'] != order['symbol'] or fact['remote'] != order.get('remote')
                        or fact['qty'] * order['qty'] <= 0 or cls._booked(journal, fid)):
                    verified.remove(oid)
                    break
                outstanding.add(oid)
                if fid not in owners:
                    additions.append((oid, fid, json.dumps(fact)))
        if additions:
            with db:
                db.executemany('INSERT INTO outstanding_fills VALUES (?,?,?)', additions)
        return outstanding

    def receive(self, venue, pending, cursor, journal, validate, direct=None, recover=None):
        """Keep disputed deliveries outside the committed report and delivery prefixes."""
        self._check()
        db = venue.db
        db.execute("CREATE INDEX IF NOT EXISTS feed_cut ON reports(json_extract(body,'$.delivery'))")
        db.execute("CREATE INDEX IF NOT EXISTS accepted ON reports(json_extract(body,'$.oid')) "
                   "WHERE json_extract(body,'$.kind')='accept'")
        db.execute("CREATE INDEX IF NOT EXISTS terminal_oid ON reports(json_extract(body,'$.oid')) "
                   "WHERE json_extract(body,'$.kind')='terminal'")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS non_acceptance ON reports(json_extract(body,'$.oid')) "
                   "WHERE json_extract(body,'$.kind')='not_accepted'")
        db.execute('CREATE TABLE IF NOT EXISTS disputed(delivery INTEGER, body TEXT, '
                   'done INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(delivery,body))')
        db.execute('CREATE TABLE IF NOT EXISTS rejection_cut(delivery INTEGER PRIMARY KEY, cursor INTEGER)')
        db.execute('CREATE TABLE IF NOT EXISTS collisions(delivery INTEGER, body TEXT, '
                   'witnessed INTEGER, PRIMARY KEY(delivery,body))')
        after = self._through(db)
        generation = self.generation
        histories = {}
        if recover is not None:
            order = pending[recover]
            target = dict(self.scope, oid=recover, symbol=order['symbol'], remote=order['remote'])
            histories[recover] = self._history(target)
        # Include deliveries arriving during the challenge in the same projection.
        rows = [] if direct else [dict(row) for row in self._transport.reports(after)]
        for index, row in enumerate(rows, after + 1):
            if type(row['delivery']) is not int or row['delivery'] != index:
                raise ValueError('external report gap')
        if direct:
            request, response, expected_generation = direct
            rows.append(response)
        tail = venue.report_tail
        db.execute('CREATE INDEX IF NOT EXISTS outstanding ON disputed(delivery) WHERE done=0')
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='outstanding_fills'").fetchone():
            with db:
                db.execute("UPDATE disputed SET done=1 WHERE done=0 AND json_extract(body,'$.kind') NOT IN ('fill','terminal')")
                db.execute('CREATE TABLE outstanding_fills(oid TEXT, fid TEXT, body TEXT, PRIMARY KEY(oid,fid))')
        identities = {}
        def identify(row):
            if row['kind'] in ('fill', 'terminal'):
                identities.setdefault(row['oid'], dict(self.scope, **{k: row[k] for k in ('oid', 'symbol', 'remote')}))
        disputes = {}
        terminals = set()
        fills = set()
        collisions = {}
        witnessed = set()
        for key, raw, witness in db.execute("""
                SELECT d.delivery, d.body, c.witnessed FROM disputed d
                LEFT JOIN collisions c USING(delivery,body)
                WHERE json_extract(d.body,'$.kind') IN ('fill','terminal') AND d.done=0
                ORDER BY d.delivery"""):
            row = json.loads(raw)
            # A pending attempt already protects its direct response and permits re-query.
            if (not key and not rows and tail == cursor
                    and pending.get(row['oid'], {}).get('cancel_id') == row.get('cancel_id')):
                continue
            if witness is not None:
                collisions.setdefault(row['fid'], set()).add((key, raw))
                if witness:
                    witnessed.add(row['fid'])
            disputes.setdefault(row['oid'], []).append((key, raw))
        pins = self._pins(db)
        if not rows and tail == cursor and not disputes and not pins and recover is None:
            return {}, True
        projected = {}
        accepted = {}
        rejected = set()
        def project(row):
            oid = row.get('oid')
            if row['kind'] == 'not_accepted':
                rejected.add(oid)
                return
            if oid in rejected or (oid and row['kind'] != 'duplicate' and self._negative(db, oid)):
                raise ValueError('receipt contradicts non-acceptance')
            order = pending.get(oid)
            if order and not order.get('remote'):
                self._receipt_identity(venue, row, order.get('attempt'), None, accepted)
                if row['kind'] == 'accept':
                    projected[oid] = dict(order, remote=row['remote'])
            if row['kind'] == 'accept' and 'submission' in row and 'final' in row:
                identify(dict(row, kind='terminal'))
            identify(row)
        committed = set()
        for raw, in db.execute('SELECT body FROM reports WHERE seq>? ORDER BY seq', (cursor,)):
            event = json.loads(raw)
            project(event)
            if recover is not None and event['kind'] == 'fill' and event['oid'] == recover:
                committed.add(event['fid'])
        for row in rows:
            project(row)
        if recover is not None:
            identities[recover] = target
        touched = set(identities)
        for oid, _, fact in pins:
            if oid in projected and projected[oid]['remote'] != fact['remote']:
                raise ValueError('conflicting receipt identity')
            identify(fact)
        # A crash can leave a committed Pool prefix without its resolution marker.
        for oid, evidence in disputes.items():
            if oid not in touched:
                identify(json.loads(evidence[0][1]))
        # A collision may name only the challenger. Include the booked owner
        # via the existing account-wide execution index, even for closed orders.
        related = set()
        for fid, evidence in collisions.items():
            related.update(json.loads(raw)['oid'] for _, raw in evidence)
            owner = self._booked(journal, fid)
            if owner:
                identify(owner)
                related.add(owner['oid'])
        histories.update((oid, self._history(identity)) for oid, identity in identities.items() if oid != recover)
        through = after if direct else after + len(rows)
        if (generation != self.generation or tail != venue.report_tail
                or direct and expected_generation != generation):
            self._retain(db, rows, cursor)
            return False
        posted = {}
        ended = set()
        verified = set()
        for oid, history in histories.items():
            if history is not None and self._prefix(journal, {oid: history}, posted, ended):
                verified.add(oid)
        outstanding = self._remember(db, journal, pending, histories, verified, posted, pins, projected)
        discharged = set()
        if collisions:
            observed = {fid for oid in related for fid in (histories[oid] or ()) if fid in collisions}
            with db:
                db.executemany('UPDATE collisions SET witnessed=1 WHERE delivery=? AND body=?',
                               (pair for fid in observed - witnessed for pair in collisions[fid]))
            if not related <= verified:
                return False
            claims = {}
            for oid in related:
                for fid, fact in histories[oid].items():
                    if fid in claims:
                        return False
                    claims[fid] = fact
            if not witnessed <= claims.keys():
                return False
            replay = {row['fid'] for row in rows if row['kind'] == 'fill' and row['fid'] in claims
                      and _same_fill(row, claims[row['fid']])}
            for fid, evidence in collisions.items():
                fact = claims.get(fid)
                # Unlike ordinary disputed positions, conflicting variants can
                # represent one execution. Require its verified posting only once.
                if not fact or fid in replay or posted.get(fact['oid'], 0) >= fact['allocation_seq']:
                    discharged.update(evidence)
                else:
                    discharged.update((key, raw) for key, raw in evidence if not _same_fill(json.loads(raw), fact))
        required = {}
        for oid, evidence in disputes.items():
            for delivery, raw in evidence:
                if (delivery, raw) in discharged:
                    continue
                original = json.loads(raw)
                (terminals if original['kind'] == 'terminal' else fills).add(oid)
                if after < delivery <= through:
                    replacement = rows[delivery - after - 1]
                    if replacement.get('oid') != oid or replacement['kind'] not in ('fill', 'terminal'):
                        return False
                    required.setdefault(delivery, []).append(original)
        cuts = dict(db.execute('SELECT delivery,cursor FROM rejection_cut WHERE delivery>? AND delivery<=?',
                               (after, through))) if required else {}
        def on_duplicate(event, first):
            # Journal has matched the earlier execution in the committed or projected prefix.
            delivery = event.get('delivery')
            if delivery not in required or event['oid'] not in verified:
                return
            if not (first['seq'] <= cuts.get(delivery, 0) or 0 < first.get('delivery', 0) < delivery):
                return
            if all(x['kind'] == 'fill' and x['fid'] == event['fid'] and _same_fill(x, event)
                   for x in required[delivery]):
                del required[delivery]
        def proven(event):
            if not self._proven(event, histories, posted):
                return False
            oid = event['oid']
            delivery = event.get('delivery')
            if delivery in required:
                originals = required[delivery]
                if event['kind'] == 'terminal' and any(x['kind'] == 'fill' for x in originals):
                    if oid in ended or event['cumulative'] != 0:
                        raise Replacement
                del required[delivery]
            if event['kind'] == 'terminal':
                ended.add(oid)
            return True
        class Replacement(Exception):
            pass
        class Unproven(Exception):
            pass
        def stage():
            if recover is None or disputes:
                yield from rows
                return
            if recover not in verified:
                raise Unproven
            history = histories[recover]
            prefix = posted.get(recover, 0)
            suffix = (fact for fid, fact in history.items()
                      if fact['allocation_seq'] > prefix and fid not in committed)
            # Only real deliveries and previously committed facts prove repeats.
            # Never classify a later reversed push as a duplicate of our own gap.
            for row in rows:
                if row['kind'] == 'fill' and row['oid'] == recover:
                    fid = row['fid']
                    fact = history.get(fid)
                    if not fact or not _same_fill(row, fact):
                        raise Unproven
                    if fact['allocation_seq'] > prefix and fid not in committed:
                        for missing in suffix:
                            if missing['fid'] == fid:
                                break
                            self._record(venue, missing, target, ('fill',))
                        else:
                            raise Unproven
                        committed.add(fid)
                yield row
            for missing in suffix:
                self._record(venue, missing, target, ('fill',))
        try:
            with db:
                for row in stage():
                    if self.asset == 'perp' and row['kind'] == 'funding':
                        if _scope(row) != _scope(self.scope):
                            raise ValueError('invalid funding scope')
                        income = {k: v for k,v in row.items() if k not in ('kind','delivery')}
                        venue.report(kind='funding_notice', income=income, delivery=row['delivery'])
                        continue
                    attempt = pending.get(row['oid'], {}).get('attempt')
                    if row['kind'] == 'accept' and 'submission' in row and row['oid'] not in pending:
                        # A bare acceptance can retire before the first submission proof arrives.
                        sent = journal.execute("SELECT body FROM events WHERE json_extract(body,'$.kind')='sending' "
                                               "AND json_extract(body,'$.oid')=? ORDER BY seq DESC LIMIT 1",
                                               (row['oid'],)).fetchone()
                        if sent:
                            attempt = json.loads(sent[0]).get('attempt')
                    if row.get('kind') == 'terminal' and not self._final(row):
                        raise ValueError('unverified external terminal')
                    terminal = row if row['kind'] == 'terminal' else None
                    if row['kind'] == 'accept' and 'submission' in row:
                        terminal = row.get('final')
                    if terminal:
                        self._terminal_identity(db, journal, row)
                    if terminal and row['oid'] in verified:
                        for key, raw in disputes.get(row['oid'], ()):
                            if key:
                                continue
                            original = json.loads(raw)
                            if original.get('verified_cancel') and self._covers(histories[row['oid']], original['cumulative']):
                                self._match_terminal(original, terminal)
                    if direct:
                        self._record(venue, row, request, ('terminal',))
                    else:
                        self._record(venue, row, attempt, delivery=row['delivery'], closed=row['oid'] not in pending)
                if not validate(proven, on_duplicate) or not touched <= verified:
                    raise Unproven
                # A repeated terminal emits a marker, not a second projection callback.
                # Its identical original must already be proven in the validated prefix.
                for delivery, originals in required.items():
                    replacement = rows[delivery - after - 1]
                    if (replacement['kind'] != 'terminal' or replacement['oid'] not in ended
                            or any(x['kind'] != 'terminal' for x in originals)):
                        raise Replacement
                resolved = {}
                for oid, evidence in disputes.items():
                    if oid not in verified or any(key > through and (key, raw) not in discharged for key, raw in evidence):
                        continue
                    history = histories[oid]
                    matched = posted.get(oid, 0) == len(history) and (bool(history) or oid in ended)
                    if oid in fills and not matched:
                        continue
                    if oid in terminals and oid not in ended:
                        order = pending.get(oid)
                        if not matched or (order and not self._covers(history, order['filled'] + abs(order['qty']))):
                            continue
                    resolved[oid] = evidence
                if ((related & disputes.keys()) - resolved.keys()
                        or any(posted.get(oid, 0) != len(histories[oid]) for oid in related)):
                    for oid in related:
                        resolved.pop(oid, None)
                complete = len(resolved) == len(disputes) and outstanding <= verified
                for oid in outstanding & verified:
                    if posted.get(oid, 0) == len(histories[oid]):
                        resolved.setdefault(oid, [])
        except (FillConflict, Unproven) as error:
            conflicts = self._collisions(journal, rows) if recover is not None or isinstance(error, FillConflict) else set()
            observed = {fid for history in histories.values() for fid in history or () if fid in conflicts}
            self._retain(db, rows, cursor, collisions=conflicts, witnessed=observed)
            if recover is None and isinstance(error, FillConflict):
                raise
            return False
        except Replacement:
            return False
        return resolved, complete

    @staticmethod
    def resolve(venue, evidence):
        # Only acknowledge the immutable dispute rows after Pool posting commits.
        if evidence:
            with venue.db:
                venue.db.executemany('DELETE FROM outstanding_fills WHERE oid=?', ((oid,) for oid in evidence))
                venue.db.executemany('DELETE FROM collisions WHERE delivery=? AND body=?',
                                     (row for group in evidence.values() for row in group))
                venue.db.executemany('UPDATE disputed SET done=1 WHERE delivery=? AND body=?',
                                     (row for group in evidence.values() for row in group))

    def cut(self, venue):
        return self.generation, self._through(venue.db)

    @staticmethod
    def _through(db):
        return db.execute("SELECT max(json_extract(body,'$.delivery')) FROM reports").fetchone()[0] or 0

    def _unused(self, request, image):
        # History covers the client ID across symbols, including closed unfilled orders.
        proof = image.get('history')
        cut = image.get('account_cut')
        if not isinstance(proof, dict):
            status = 'missing'
        elif any(proof.get(k) != v for k,v in request.items() if k != 'challenge'):
            status = 'conflict'
        elif (proof.get('challenge') != request['challenge'] or type(proof.get('through')) is not int
              or proof['through'] != image['through'] or not isinstance(cut, str)
              or not cut.strip() or proof.get('account_cut') != cut):
            status = 'stale'
        elif proof.get('ever_accepted') is True:
            status = 'accepted'
        elif proof.get('outcome') == 'not_found':
            status = 'not_found'
        elif (proof.get('outcome') == 'history' and proof.get('account_lifetime') is True
              and proof.get('complete') is True and proof.get('ever_accepted') is False):
            status = 'unused'
        else:
            status = 'incomplete'
        self.history_results[request['oid']] = status
        return status == 'unused'

    def recovered(self, venue, account, journal, oid=None, *, post=None, generation=None):
        """Require one independently captured, complete account image at the feed cut.

        The transport captures after receiving the challenge. It supplies the cut,
        not a copy of a requested cursor. Executions cover the account from opening.
        Both snapshots include complete lifetime acceptances keyed by unique
        customer ID (symbol and remote ID), atomically captured with account
        facts and, for dispatch, the requested ID proof at a venue-issued
        account_cut. The delivery cursor alone does not identify that state.
        Quantities are signed lots; cash excludes unrealized P&L and reservations.
        """
        self._wallet = None
        self._check()
        if venue.db.execute('SELECT EXISTS(SELECT 1 FROM outstanding_fills)').fetchone()[0]:
            return False
        challenge = uuid4().hex
        if oid is None:
            capture = getattr(self._transport, 'account_snapshot', None)
        else:
            self.history_results[oid] = 'missing'
            capture = getattr(self._transport, 'admission_snapshot', None)
            request = dict(self.scope, oid=oid, symbol=account.pending[oid]['symbol'], challenge=challenge)
        if capture is None or any(o['status'] not in ('READY', 'LIVE')
                                  or ('observed_lots' in o and o['filled'] < o['observed_lots'])
                                  for o in account.pending.values()):
            return False
        try:
            image = capture(challenge) if oid is None else capture(dict(request))
        except (TimeoutError, ConnectionError):
            return False
        self._check()
        if (not isinstance(image, dict) or _scope(image) != _scope(self.scope)
                or image.get('challenge') != challenge or image.get('complete') is not True
                or type(image.get('through')) is not int or image['through'] != self._through(venue.db)):
            return False
        if oid is not None and not self._unused(request, image):
            return False
        positions = {s: q for s in account.positions if (q := account.position(s))}
        orders = {oid: {k: o[k] for k in ('symbol', 'remote', 'qty', 'filled', 'limit', 'tif', 'reduce_only')}
                  for oid, o in account.pending.items() if o['status'] == 'LIVE'}
        # Canonical JSON preserves integer/boolean distinctions in the synthetic wire format.
        def same(key, expected):
            actual = image.get(key)
            if key == 'executions' and _equal_scalar_fills(actual, expected):
                return True
            return json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)
        basis = 'stock_cash' if self.asset == 'stock' else 'usdm_wallet'
        if not isinstance(image.get('cash'), str):
            return False
        try:
            cash = Decimal(image['cash'])
        except InvalidOperation:
            return False
        if (image.get('cash_basis') != basis or not cash.is_finite() or (self.asset != 'perp' and cash != account.cash)
                or not same('positions', positions) or not same('open_orders', orders)):
            return False
        cut = image.get('account_cut')
        if not isinstance(cut, str) or not cut.strip() or image.get('account_lifetime') is not True:
            return False
        fills = {}
        accepts = {}
        minimum = {}
        ranks = {}
        for raw, in journal.execute("SELECT body FROM events WHERE json_extract(body,'$.kind') IN ('accept','fill') ORDER BY seq"):
            accepted = self._decoded_events.get(raw)
            if accepted is None:
                event = json.loads(raw)
                if event['kind'] == 'accept':
                    accepted = (event['oid'], event['symbol'], event['remote'],
                                _accepted_lots(event['submission']) if 'submission' in event else None)
                    if len(self._decoded_events) < 1024:
                        self._decoded_events[raw] = accepted
            if accepted is not None:
                oid, symbol, remote, lots = accepted
                if lots is not None:
                    minimum[oid] = max(minimum.get(oid, 0), lots)
                identity = {'symbol': symbol, 'remote': remote}
                if accepts.setdefault(oid, identity) != identity:
                    return False
                continue
            oid = event['oid']
            ranks[oid] = ranks.get(oid, 0) + 1
            fills[event['fid']] = {k: event[k] for k in ('oid', 'remote', 'symbol', 'qty', 'price',
                                                         'fee', 'executed_at', 'settle_at')}
            fills[event['fid']]['allocation_seq'] = ranks[oid]
        if not same('acceptances', accepts) or not same('executions', fills):
            return False
        if minimum:
            for fill in fills.values():
                oid = fill['oid']
                if oid in minimum:
                    minimum[oid] -= abs(fill['qty'])
            if any(n > 0 for n in minimum.values()):
                return False
        if self.asset == 'perp':
            from synthetic_income import reconcile
            return reconcile(self, venue, account, journal, image, fills, cash, post, generation)
        return True

    def _receipt_identity(self, venue, row, request, expected, projected=None):
        self._check()
        kind = row.get('kind')
        if _scope(row) != _scope(self.scope) or (expected and kind not in expected):
            raise ValueError('invalid receipt scope or kind')
        oid, symbol, remote = row['oid'], row['symbol'], row['remote']
        if not remote or type(remote) not in (str, int):
            raise ValueError('invalid remote identity')
        if request and (oid, symbol) != (request['oid'], request['symbol']):
            raise ValueError('wrong receipt order')
        accepted = (projected or {}).get(oid) or venue.db.execute("""
            SELECT json_extract(body,'$.symbol'), json_extract(body,'$.remote'),
                   json_extract(body,'$.accepted_at') FROM reports
            WHERE json_extract(body,'$.kind')='accept' AND json_extract(body,'$.oid')=?
        """, (oid,)).fetchone()
        if accepted is None:
            if kind != 'accept' or not request:
                raise ValueError('missing explicit acceptance')
        elif accepted[:2] != (symbol, remote) or (kind == 'accept' and accepted[2] != row['accepted_at']):
            raise ValueError('conflicting receipt identity')
        if projected is not None and kind == 'accept':
            if type(row['accepted_at']) is not int:
                raise ValueError('invalid receipt')
            projected[oid] = (symbol, remote, row['accepted_at'])

    @staticmethod
    def _negative(db, oid):
        return db.execute("SELECT body FROM reports WHERE json_extract(body,'$.kind')='not_accepted' "
                          "AND json_extract(body,'$.oid')=?", (oid,)).fetchone()

    def _non_acceptance(self, venue, row, request, delivery):
        self._check()
        proof = dict(row)
        proof.pop('delivery', None)
        oid = proof['oid']
        prior = self._negative(venue.db, oid)
        if prior:
            original = json.loads(prior[0])['proof']
            if json.dumps(original, sort_keys=True) != json.dumps(proof, sort_keys=True):
                raise ValueError('conflicting non-acceptance')
            venue.report(kind='duplicate', delivery=delivery)
            return
        observed = proof.get('observed_ns')
        if (not request or _scope(proof) != _scope(self.scope) or oid != request['oid']
                or proof.get('symbol') != request['symbol'] or 'remote' in proof or 'accepted_at' in proof
                or json.dumps(proof.get('attempt'), sort_keys=True) != json.dumps(request, sort_keys=True)
                or type(observed) is not int or observed < request['attempt_ns']
                or proof.get('authoritative') is not True or proof.get('accepted') is not False
                or proof.get('will_execute') is not False or not proof.get('evidence')
                or venue.db.execute("SELECT 1 FROM reports WHERE json_extract(body,'$.kind')='accept' "
                                    "AND json_extract(body,'$.oid')=?", (oid,)).fetchone()):
            raise ValueError('unverified submission non-acceptance')
        event = dict(self.scope, kind='not_accepted', oid=oid, symbol=request['symbol'],
                     observed_ns=observed, proof=proof)
        if delivery is not None:
            event['delivery'] = delivery
        venue.report(**event)

    @staticmethod
    def _match_terminal(original, row):
        if any(type(original[k]) is not type(row[k]) or original[k] != row[k]
               for k in ('ended_at', 'reason', 'cumulative')):
            raise ValueError('conflicting cancellation terminal')

    @staticmethod
    def _terminal_identity(db, journal, row):
        oid = row['oid']
        if 'cancel_id' in row:
            token = row['cancel_id']
            attempt = journal.execute("SELECT json_extract(body,'$.cancel_id') FROM events "
                                      "WHERE json_extract(body,'$.oid')=? AND json_extract(body,'$.kind')='cancel_attempt' "
                                      "ORDER BY seq DESC LIMIT 1", (oid,)).fetchone()
            if attempt != (token,) or db.execute(
                    "SELECT 1 FROM reports WHERE json_extract(body,'$.oid')=? AND json_extract(body,'$.cancel_id')=? "
                    "AND json_extract(body,'$.kind') IN ('cancel_rejected','cancel_not_accepted')", (oid, token)).fetchone():
                raise ValueError('wrong cancellation attempt')

    def _record(self, venue, row, request, expected=None, delivery=None, *, closed=False):
        if row.get('kind') == 'not_accepted' and (not expected or 'not_accepted' in expected):
            return self._non_acceptance(venue, row, request, delivery)
        self._receipt_identity(venue, row, request, expected)
        kind = row['kind']
        oid, symbol, remote = row['oid'], row['symbol'], row['remote']
        if kind == 'cancel_rejected':
            token = row.get('cancel_id')
            if not isinstance(token, str) or not token:
                raise ValueError('missing cancellation identity')
        fields = {'cancel_rejected': ('rejected_at', 'cancel_id'),
                  'accept': ('accepted_at',), 'terminal': ('ended_at','reason','cumulative'),
                  'fill': ('executed_at','fid','qty','price','fee')}
        if expected and kind == 'cancel_not_accepted':
            fields[kind] = ('observed_at', 'accepted', 'will_execute')
        if kind not in fields or type(row[fields[kind][0]]) is not int:
            raise ValueError('invalid receipt')
        event = dict(self.scope, kind=kind, oid=oid, symbol=symbol, remote=remote,
                     **{key: row[key] for key in fields[kind]})
        if kind == 'accept' and 'submission' in row:
            from submission_rejection import SubmissionCapture
            proof = row['submission']
            prior = list(_submissions(venue.db, oid))
            attempt = request or (prior[0]['attempt'] if prior else None)
            if not attempt or json.dumps(proof['attempt'], sort_keys=True) != json.dumps(attempt, sort_keys=True):
                raise ValueError('wrong submission attempt')
            capture = SubmissionCapture(attempt, self.scope, get_confirmed_writes=proof['get_confirmed_writes'])
            for exchange in proof['exchanges']:
                capture.response(**exchange)
            verified = capture.finish()
            if not verified or any(verified.get(k) != v for k, v in event.items()):
                raise ValueError('unverified submission acceptance')
            if verified.get('final') != row.get('final'):
                raise ValueError('inconsistent final order snapshot')
            event['submission'] = verified['submission']
            minimum = _accepted_lots(event['submission'])
            if minimum and venue.db.execute(
                    "SELECT 1 FROM reports WHERE json_extract(body,'$.kind')='terminal' "
                    "AND json_extract(body,'$.oid')=? AND json_extract(body,'$.cumulative')<?",
                    (oid, minimum)).fetchone():
                raise ValueError('acceptance exceeds final cumulative quantity')
            repeated = verified['submission'] in prior
            if 'final' in verified:
                if not repeated:
                    venue.report(**event)
                terminal = dict(self.scope, kind='terminal', oid=oid, symbol=symbol, remote=remote,
                                **verified['final'])
                if 'cancel_id' in row:
                    terminal['cancel_id'] = row['cancel_id']
                return self._record(venue, terminal, attempt, ('terminal',), delivery, closed=closed)
            if repeated:
                return venue.report(kind='duplicate', delivery=delivery)
        if kind == 'terminal':
            if type(event['cumulative']) is int and any(
                    event['cumulative'] < _accepted_lots(proof) for proof in _submissions(venue.db, oid)):
                raise ValueError('final cumulative quantity below accepted fills')
            if 'cancel_id' in row:
                event['cancel_id'] = row['cancel_id']
            repeated = False
            for raw, in venue.db.execute("SELECT body FROM reports WHERE json_extract(body,'$.oid')=? "
                                         "AND json_extract(body,'$.kind')='terminal'", (oid,)):
                original = json.loads(raw)
                if type(event['cumulative']) is not int or original['cumulative'] != event['cumulative']:
                    if closed:
                        raise ValueError('conflicting closed order cumulative quantity')
                    raise ValueError('conflicting final cumulative quantity')
                self._match_terminal(original, event)
                repeated = True
            if repeated:
                if delivery is not None:
                    venue.report(kind='duplicate', delivery=delivery)
                return
        if expected and 'cancel_id' in request:
            event.setdefault('cancel_id', request['cancel_id'])
        if kind == 'fill':
            if not isinstance(row['fid'], str) or not row['fid']:
                raise ValueError('missing execution id')
            # One-based venue allocation order per distinct execution, independent of delivery.
            if type(row.get('allocation_seq')) is not int or row['allocation_seq'] < 1:
                raise ValueError('missing authoritative allocation sequence')
            event['allocation_seq'] = row['allocation_seq']
            event['settle_at'] = row.get('settle_at')
        if delivery is not None:
            event['delivery'] = delivery
        venue.report(**event)

    def inspect(self, oid, order):
        self._check()
        attempt = order['attempt']
        try:
            query = self._transport.query(order['symbol'], oid)
        except (TimeoutError, ConnectionError):
            query = dict(self.scope, symbol=order['symbol'], oid=oid, outcome='failed')
        # The pre-dispatch timestamp bounds submission from below, not an ACK.
        issuance = dict(attempt, sent_ns=attempt['attempt_ns'])
        candidate = {}
        self.results[oid] = inspect_unknown(self.asset, oid, order, query, issuance=issuance, observation=candidate)
        if candidate and candidate not in order.get('observations', ()):
            return dict(kind='order_observation', oid=oid, attempt=attempt, observed_ns=query['observed_ns'],
                        candidate=candidate)
