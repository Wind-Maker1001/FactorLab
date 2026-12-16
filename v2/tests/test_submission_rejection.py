import os
import subprocess
import sys
from decimal import Decimal
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from submission_rejection import SubmissionCapture
from test_synthetic_orders import Host, setup


class AcceptedMinimum(TestCase):
    def test_reopen_and_terminal(self):
        for asset in ('stock', 'perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                self.exercise(Path(tmp), asset)

    def test_observed_and_confirmed_minimum(self):
        for asset in ('stock', 'perp'):
            for candidate, confirmed in ((1, 1), (2, 1), (1, 2)):
                for bare_first in (False, True):
                    with self.subTest(asset=asset, candidate=candidate, confirmed=confirmed,
                                      bare_first=bare_first), TemporaryDirectory() as tmp:
                        self.exercise(Path(tmp), asset, candidate, confirmed, bare_first)

    def test_late_submission_after_retirement(self):
        for asset in ('stock', 'perp'):
            for late in ('cancel', 'filled'):
                with self.subTest(asset=asset, late=late), TemporaryDirectory() as tmp:
                    self.exercise(Path(tmp), asset, candidate=1, late=late)

    def test_sibling_dispatch_after_cancel_timeout(self):
        for asset in ('stock', 'perp'):
            for terminal_first in (True, False):
                for at in (125, 179, 180):
                    with self.subTest(asset=asset, terminal_first=terminal_first, at=at), TemporaryDirectory() as tmp:
                        self.exercise(Path(tmp), asset, race=(terminal_first, at))

    def test_overnight_control_and_attribution(self):
        for asset in ('stock', 'perp'):
            for block in ('stop', 'halt', 'pause'):
                with self.subTest(asset=asset, block=block), TemporaryDirectory() as tmp:
                    self.exercise(Path(tmp), asset, race=(True, 86460), block=block)

    def test_rejected_cancel_after_timeout(self):
        for asset in ('stock', 'perp'):
            for reject_first in (False, True):
                with self.subTest(asset=asset, reject_first=reject_first), TemporaryDirectory() as tmp:
                    self.exercise(Path(tmp), asset, race=(False, 180), reject_first=reject_first)

    def exercise(self, root, asset, candidate=0, confirmed=0, bare_first=False, late=None, race=None, block=None,
                 reject_first=None):
        size = 3 if candidate else 2
        _, ticks, w, adapter, _ = setup(root, asset, 'failed')
        stock = asset == 'stock'
        price = '100' if stock else '100000'
        reserve = Decimal('200.10' if stock else '66.78')
        sent, calls, rows = [], [], []
        accepted, live, fills = {}, {}, {}

        def decide(m, t, f, state, context):
            calls.append(t)
            if reject_first is not None and t in (240, 300):
                return {context['instance']: dict(cancel_oids=[a], expires_at=t + 60)}, state
            if race and t == 120:
                owner = context['instance']
                action = dict(cancel_oids=[sent[0]['oid']]) if owner == 'A' else dict(
                    orders=[dict(symbol='X', key='next', qty=size, limit=int(price))])
                return {owner: dict(action, expires_at=180)}, state
            if t != 60:
                return {}, state
            k = context['instance']
            return {k: dict(orders=[dict(symbol='X', key='entry', qty=size, limit=int(price))], expires_at=120)}, state

        def host():
            return Host(root, asset, {k: (1, decide) for k in ('A' if candidate else 'AB')}, adapter=adapter)

        def send(attempt):
            sent.append(attempt)
            oid = attempt['oid']
            identity = accepted[oid] = dict(symbol='X', remote=str(len(sent)) if stock else len(sent))
            live[oid] = dict(identity, qty=size, filled=0, limit='100.00' if stock else '100000.0',
                             tif='GTC', reduce_only=False)
            if late:
                raise TimeoutError
            if candidate:
                return None
            return dict(w.scope, **identity, oid=oid, kind='accept', accepted_at=60)

        def receipt(attempt, qty):
            capture = SubmissionCapture(attempt, w.scope, get_confirmed_writes=False)
            oid = attempt['oid']
            remote = accepted[oid]['remote']
            if stock:
                params = dict(symbol='X', client_order_id=oid, qty=str(size), side='buy', type='limit',
                              limit_price=price, time_in_force='gtc')
                row = dict(params, id=remote, filled_qty=str(qty), filled_avg_price=price if qty else None,
                           status='partially_filled' if qty else 'new', submitted_at='1970-01-01T00:01:00Z',
                           updated_at='1970-01-01T00:01:20Z' if qty else '1970-01-01T00:01:00Z')
                capture.response(w.scope, 'POST', '/v2/orders', params, 201, row, 90000000000)
            else:
                params = dict(symbol='X', newClientOrderId=oid, quantity=str(Decimal(size)/1000), side='BUY', type='LIMIT',
                              price=price, timeInForce='GTC', positionSide='BOTH', reduceOnly='false',
                              newOrderRespType='RESULT')
                row = dict(symbol='X', clientOrderId=oid, orderId=remote, origQty=str(Decimal(size)/1000), side='BUY',
                           type='LIMIT', price=price, timeInForce='GTC', positionSide='BOTH', reduceOnly=False,
                           executedQty='0', time=60000, updateTime=60000, status='NEW')
                capture.response(w.scope, 'POST', '/fapi/v1/order', params, 200, row, 65000000000)
                final = dict(row, executedQty=str(Decimal(qty)/1000), cumQuote=str(qty * 100),
                             status='PARTIALLY_FILLED' if qty else 'NEW', updateTime=80000 if qty else 60000)
                capture.response(w.scope, 'GET', '/fapi/v1/order', dict(symbol='X', origClientOrderId=oid),
                                 200, final, 90000000000)
            return capture.finish()

        def push(row):
            rows.append(dict(row, delivery=len(rows) + 1))

        def fill(oid, fid):
            seq = live[oid]['filled'] + 1
            live[oid].update(qty=size-seq, filled=seq)
            fact = fills[fid] = dict(accepted[oid], oid=oid, qty=1, price=price, fee='0.05',
                                     executed_at=80, settle_at=None, allocation_seq=seq)
            push(dict(w.scope, **fact, kind='fill', fid=fid))

        def snapshot(ch):
            return dict(w.opening_snapshot(ch), through=len(rows), acceptances=accepted, open_orders=live,
                        executions=fills, positions={'X': len(fills)} if fills else {},
                        cash=str(10000 - len(fills) * Decimal('100.05' if stock else '0.05')))

        w.send = send
        w.account_snapshot = snapshot
        w.reports = lambda after: rows[after:]
        w.query_fills = lambda req: [dict(req, authoritative=True, complete=True, page=1, pages=1,
            fills=[dict(w.scope, **fact, kind='fill', fid=fid) for fid, fact in fills.items()
                   if fact['oid'] == req['oid']])]
        if race:
            terminal_first, at = race
            attempts = []
            def cancel(req):
                attempts.append(req)
                raise TimeoutError
            w.cancel = cancel
            with host() as h:
                self.assertTrue(h.tick(60, ticks))
                a, b = (item['oid'] for item in sent)
                with self.assertRaises(TimeoutError):
                    h.tick(120, ticks)
                p = h.portfolio
                ready, = set(p.account.pending) - {a, b}
                self.assertEqual(p.account.reserved, reserve * 3)
                if block:
                    h.pause('A', 121)
                    (p.halt if block == 'pause' else getattr(p, block))(122)
                    self.assertNotIn(ready, p.account.pending)
                    self.assertEqual(p.account.reserved, reserve * 2)
                    calls.clear()
                p.checkpoint()
            request, = attempts
            end = dict(request, kind='terminal', reason='canceled', authoritative=True,
                       final_cumulative=True, ended_at=122, cumulative=1)
            fill(b, 'sibling')
            if reject_first is not None:
                rejected = dict(request, kind='cancel_rejected', rejected_at=122)
                if reject_first:
                    push(rejected)
                else:
                    fill(a, 'target')
                with host() as h:
                    p = h.portfolio
                    p.reconcile(123)
                    self.assertEqual('cancel_id' in p.account.pending[a], not reject_first)
                    self.assertEqual(p.account.reserved, reserve * (5 if reject_first else 4) / 2)
                    p.checkpoint()
                if reject_first:
                    fill(a, 'target')
                else:
                    push(rejected)
                with host() as h:
                    p = h.portfolio
                    self.assertTrue(p.resume(at))
                    self.assertNotIn(ready, p.account.pending)
                    self.assertEqual(p.account.reserved, reserve)
                    with self.assertRaisesRegex(ValueError, 'B: foreign cancellation'):
                        h.tick(240, ticks, due={'B'})
                    self.assertEqual(attempts, [request])
                    with self.assertRaises(TimeoutError):
                        h.tick(300, ticks, due={'A'})
                    _, retry = attempts
                    self.assertNotEqual(retry['cancel_id'], request['cancel_id'])
                    p.checkpoint()
                push(rejected)
                fill(b, 'sibling-final')
                push(dict(w.scope, **accepted[b], kind='terminal', oid=b, reason='filled',
                          authoritative=True, final_cumulative=True, cumulative=2, ended_at=301))
                del live[b]
                with host() as h:
                    p = h.portfolio
                    self.assertFalse(p.resume(302))
                    self.assertEqual(p.account.pending[a]['cancel_id'], retry['cancel_id'])
                    self.assertEqual(p.account.pending[a]['owners'], {'A': 1})
                    self.assertEqual(p.account.reserved, reserve / 2)
                    self.assertEqual(p.account.positions['X'], {'A': 1, 'B': 2})
                    p.checkpoint()
                push(dict(end, cancel_id=retry['cancel_id'], ended_at=303))
                del live[a]
                with host() as h:
                    self.assertTrue(h.portfolio.resume(304))
                    self.assertEqual(h.portfolio.account.reserved, 0)
                    self.assertEqual([s['oid'] for s in sent], [a, b])
                    self.assertEqual(attempts, [request, retry])
                    for owner, oid in [('A', a), ('B', b)]:
                        changes = h.order_view(owner)['changes']
                        self.assertEqual({e['oid'] for e in changes}, {oid} if owner == 'A' else {oid, ready})
                        self.assertEqual([e['reason'] for e in changes if e['oid'] == ready],
                                         [] if owner == 'A' else ['unsent'])
                        self.assertEqual(sum(e['kind'] == 'cancel_attempt' for e in changes), 2 if owner == 'A' else 0)
                return
            if terminal_first:
                push(end)
            fill(a, 'target')
            delayed = rows.pop()
            if block:
                fills['target']['fee'] = delayed['fee'] = '0.03'
                fills['sibling']['fee'] = rows[0]['fee'] = '0.07'
                with host() as h:
                    p = h.portfolio
                    self.assertFalse(h.tick(at, ticks))
                    self.assertFalse(p.resume(at))
                    p.reconcile(at)
                    self.assertEqual(p.account.pending[a]['status'], 'AWAITING_FILLS')
                    self.assertEqual(p.account.positions['X'], {'B': 1})
                    self.assertEqual(p.account.reserved, reserve * 3 / 2)
                    self.assertFalse(calls)
                    if block == 'pause':
                        p.clear_halt(at)
                    p.checkpoint()
                rows.append(delayed)
                push(end)
                push(delayed)
                del live[a]
                with host() as h:
                    p = h.portfolio
                    self.assertTrue(p.reconcile(at + 1))
                    self.assertEqual(p.account.positions['X'], {'A': 1, 'B': 1})
                    self.assertEqual(p.account.flows, {'A': Decimal('-100.03'), 'B': Decimal('-100.07')})
                    self.assertEqual(p.account.reserved, reserve / 2)
                    self.assertEqual(p.account.pending[b]['owners'], {'B': 1})
                    if block != 'pause':
                        self.assertFalse(h.tick(at + 60, ticks))
                        self.assertFalse(calls)
                        getattr(p, 'clear_' + block)(at + 60)
                    p.checkpoint()
                with host() as h:
                    self.assertTrue(h.tick(at + 60, ticks))
                    self.assertEqual(calls, [at + 60])
                    self.assertTrue(h.portfolio.account.state['A']['paused'])
                    for owner, fid in [('A', 'target'), ('B', 'sibling')]:
                        events = h.order_view(owner)['changes']
                        self.assertEqual([e['fid'] for e in events if e['kind'] == 'fill'], [fid])
                    self.assertEqual([s['oid'] for s in sent], [a, b])
                    self.assertEqual(attempts, [request])
                return
            if not terminal_first:
                rows.append(delayed)
            with host() as h:
                p = h.portfolio
                self.assertFalse(p.resume(123))
                self.assertEqual(p.account.pending[ready]['status'], 'READY')
                self.assertEqual(len(sent), 2)
                self.assertEqual(p.account.positions['X'].get('B'), 1)
                p.checkpoint()
            if terminal_first:
                rows.append(delayed)
            push(end)
            del live[a]
            with host() as h:
                p = h.portfolio
                if at == 179:
                    def lose_ack(attempt):
                        push(send(attempt))
                        raise TimeoutError
                    w.send = lose_ack
                    with self.assertRaises(TimeoutError):
                        p.resume(at)
                    self.assertEqual(p.account.pending[ready]['status'], 'UNKNOWN')
                else:
                    self.assertTrue(p.resume(at))
                self.assertEqual(p.account.positions['X'], {'A': 1, 'B': 1})
                self.assertNotIn(a, p.account.pending)
                self.assertEqual(p.account.reserved, reserve / 2 + (reserve if at < 180 else 0))
                p.checkpoint()
            with host() as h:
                self.assertTrue(h.portfolio.resume(181))
                if at < 180:
                    self.assertEqual(h.portfolio.account.pending[ready]['status'], 'LIVE')
                self.assertEqual([s['oid'] for s in sent], [a, b] + ([ready] if at < 180 else []))
                self.assertEqual(attempts, [request])
            return
        if late:
            with host() as h, self.assertRaises(TimeoutError):
                h.tick(60, ticks)
            first, = sent
            oid = first['oid']
            proof = receipt(first, candidate)
            w.query = lambda *_: dict(w.scope, symbol='X', oid=oid, outcome='found',
                                      observed_ns=95000000000, row=proof['submission']['exchanges'][-1]['body'])
            push(dict(w.scope, **accepted[oid], oid=oid, kind='accept', accepted_at=60))
            with host() as h:
                self.assertFalse(h.tick(120, ticks))
                self.assertEqual(h.portfolio.account.pending[oid]['observed_lots'], candidate)
                fill(oid, 'first')
                if late == 'cancel':
                    w.cancel = lambda req: None
                    h.portfolio.cancel(oid, 121)
                else:
                    fill(oid, 'second')
                    fill(oid, 'third')
                    self.assertTrue(h.portfolio.reconcile(121))
            with host() as h:
                if late == 'cancel':
                    w.query_cancel = lambda req: dict(req, kind='terminal', authoritative=True,
                        final_cumulative=True, reason='canceled', ended_at=122, cumulative=1)
                    self.assertEqual(h.portfolio.recover_cancel(oid, 123), 'terminal')
                self.assertNotIn(oid, h.portfolio.account.pending)
                del live[oid]
                h.portfolio.checkpoint()
            with host() as h:
                wrong = receipt(first, candidate)
                wrong['submission']['attempt'] = dict(first, attempt_ns=first['attempt_ns'] + 1)
                push(wrong)
                with self.assertRaisesRegex(ValueError, 'wrong submission attempt'):
                    h.portfolio.resume(179)
                rows.pop()
                push(proof)
                self.assertTrue(h.tick(180, ticks))
                self.assertEqual(len(sent), 1)
                self.assertEqual(h.portfolio.account.reserved, 0)
                if late == 'cancel':
                    push(receipt(first, 2))
                    with self.assertRaisesRegex(ValueError, 'exceeds final'):
                        h.portfolio.resume(181)
            return
        if candidate:
            with host() as h:
                h.tick(60, ticks)
                calls.clear()
                first, = sent
                oid = first['oid']
                observed = receipt(first, candidate)['submission']['exchanges'][-1]['body']
                w.query = lambda *_: dict(w.scope, symbol='X', oid=oid, outcome='found',
                                          observed_ns=95000000000, row=observed)
                self.assertFalse(h.portfolio.resume(100))
                self.assertEqual(adapter.results[oid]['status'], 'candidate_only')
                h.portfolio.checkpoint()
            proof = receipt(first, confirmed)
            bare = dict(w.scope, **accepted[oid], oid=oid, kind='accept', accepted_at=60)
            with host() as h:
                for item in ((bare, proof) if bare_first else (proof, bare)):
                    push(item)
                push(proof)
                self.assertFalse(h.tick(120, ticks))
                self.assertEqual(h.portfolio.account.reserved, reserve * size / 2)
                self.assertEqual(h.portfolio.account.cash, 10000)
                self.assertFalse(calls)
            floor = max(candidate, confirmed)
            for seq in range(1, floor + 1):
                with host() as h:
                    self.assertFalse(h.portfolio.resume(61 + 60 * seq))
                    if seq == 2:
                        p = h.portfolio
                        cut = adapter.cut(p.venue)[1]
                        push(dict(w.scope, **accepted[oid], oid=oid, kind='terminal', authoritative=True,
                                  final_cumulative=True, reason='canceled', ended_at=180, cumulative=1))
                        reason = 'below accepted fills' if confirmed == 2 else 'contradicts observed'
                        with self.assertRaisesRegex(ValueError, reason):
                            p.resume(182)
                        self.assertEqual(adapter.cut(p.venue)[1], cut)
                        self.assertEqual(p.account.reserved, reserve)
                        rows.pop()
                    fill(oid, str(seq))
                    self.assertEqual(h.tick(120 + 60 * seq, ticks), seq == floor)
                    self.assertEqual(len(calls), int(seq == floor))
                    self.assertEqual(h.portfolio.account.reserved, reserve * (size - seq) / 2)
                    self.assertEqual(h.portfolio.account.position('X'), seq)
                    h.portfolio.checkpoint()
            with host() as h:
                self.assertTrue(h.tick(300, ticks))
                self.assertEqual(h.portfolio.account.position('X'), floor)
                self.assertEqual(len(sent), 1)
            return
        with host() as h:
            self.assertTrue(h.tick(60, ticks))
            calls.clear()
            first, other = sent
            oid = first['oid']
            proof = receipt(first, 1)
            push(proof)
            self.assertFalse(h.tick(120, ticks))
            self.assertEqual(h.portfolio.account.cash, 10000)
            self.assertEqual(h.portfolio.account.reserved, 2 * reserve)
            h.portfolio.checkpoint()
        with host() as h:
            p = h.portfolio
            push(receipt(first, 0))
            push(proof)
            fill(other['oid'], 'other')
            self.assertFalse(h.tick(180, ticks))
            self.assertEqual(calls, [])
            self.assertEqual(p.account.reserved, reserve * 3 / 2)
            self.assertEqual(p.account.pending[oid]['filled'], 0)
            terminal = dict(w.scope, **accepted[oid], oid=oid, kind='terminal', authoritative=True,
                            final_cumulative=True, reason='canceled', ended_at=170, cumulative=0)
            push(terminal)
            cut = adapter.cut(p.venue)[1]
            with self.assertRaisesRegex(ValueError, 'below accepted fills'):
                p.resume(181)
            self.assertEqual(adapter.cut(p.venue)[1], cut)
            self.assertEqual(p.account.reserved, reserve * 3 / 2)
            rows.pop()
            fill(oid, 'first')
            self.assertTrue(h.tick(240, ticks))
            self.assertEqual(p.account.reserved, reserve)
            self.assertEqual(p.account.position('X'), 2)
            self.assertEqual(p.account.cash, Decimal('9799.90' if stock else '9999.90'))
        with host() as h:
            push(proof)
            self.assertTrue(h.tick(300, ticks))
            self.assertEqual(h.portfolio.account.reserved, reserve)
            self.assertEqual(len(sent), 2)


class SubmissionRejection(TestCase):
    def setUp(self):
        self.scope = dict(venue='usdm', environment='demo', account='a')
        self.attempt = dict(self.scope, symbol='BTCUSDT', oid='limit-1', attempt_ns=10, qty=2,
                            lot_size='0.001', limit='100000', tif='GTC', reduce_only=False)
        self.post = dict(serving_scope=self.scope, method='POST', path='/fapi/v1/order', status=400,
                         params=dict(symbol='BTCUSDT', newClientOrderId='limit-1', quantity='0.002',
                                     price='100000.0', side='BUY', type='LIMIT', timeInForce='GTC',
                                     positionSide='BOTH', reduceOnly='false', newOrderRespType='RESULT'),
                         body={'code': -2019, 'msg': 'Margin insufficient'}, observed_ns=11)
        self.get = dict(serving_scope=self.scope, method='GET', path='/fapi/v1/order', status=400,
                        params=dict(symbol='BTCUSDT', origClientOrderId='limit-1'),
                        body={'code': -2013, 'msg': 'Order does not exist'}, observed_ns=12)

    def convert(self, *chain, scope=None, confirm=True):
        c = SubmissionCapture(self.attempt, self.scope if scope is None else scope,
                              get_confirmed_writes=confirm)
        for exchange in chain:
            c.response(**exchange)
        return c.finish()

    def test_chain(self):
        p, g = self.post, self.get
        proof = self.convert(p, g)
        self.assertEqual(proof['attempt'], self.attempt)
        self.assertEqual([x['body'] for x in proof['evidence']['exchanges']], [p['body'], g['body']])
        self.assertNotIn('remote', proof)
        self.assertEqual(self.convert(p, confirm=False)['observed_ns'], 11)
        for chain in ((), (g,), (p,), (g, p), (p, p, g), (p, g, g), (p, g, p)):
            self.assertIsNone(self.convert(*chain))
        self.assertIsNone(self.convert(p, g, confirm=False))
        for field in self.scope:
            foreign = dict(self.scope, **{field: 'other'})
            self.assertIsNone(self.convert(p, g, scope=foreign))
            self.assertIsNone(self.convert(dict(p, serving_scope=foreign), g))
            self.assertIsNone(self.convert(p, dict(g, serving_scope=foreign)))
        for exchange in (p, g):
            for field in exchange['params']:
                wrong = dict(exchange, params=dict(exchange['params'], **{field: 'other'}))
                self.assertIsNone(self.convert(wrong, g) if exchange is p else self.convert(p, wrong))
        self.assertIsNone(self.convert(dict(p, observed_ns=9), g))
        self.assertIsNone(self.convert(p, dict(g, observed_ns=10)))
        self.assertIsNone(self.convert(p, dict(g, status=200, body={'orderId': 1})))
        self.assertIsNone(self.convert(p, dict(g, status=503)))

    def test_success_requires_original_post(self):
        row = dict(symbol='BTCUSDT', clientOrderId='limit-1', orderId=777, origQty='0.002',
                   price='100000', type='LIMIT', side='BUY', positionSide='BOTH', timeInForce='GTC',
                   reduceOnly=False, status='NEW', executedQty='0', cumQuote='0', time=1, updateTime=1)
        post = dict(self.post, status=200, body=dict(row, signature='private'), observed_ns=2000000)
        get = dict(self.get, status=200, body=row, observed_ns=3000000)
        accepted = self.convert(post, get)
        self.assertEqual((accepted['kind'], accepted['remote']), ('accept', 777))
        self.assertNotIn('private', str(accepted))
        self.assertEqual(accepted['submission']['exchanges'][0]['body'], row)
        self.assertIsNone(self.convert(get))
        self.assertIsNone(self.convert(post))
        self.assertIsNone(self.convert(post, dict(get, body=dict(row, orderId=1))))
        self.assertIsNone(self.convert(post, dict(get, serving_scope=dict(self.scope, account='other'))))
        self.assertIsNone(self.convert(dict(post, params=dict(post['params'], quantity='0.003')), get))
        self.assertIsNone(self.convert(dict(post, body=dict(row, clientOrderId='other')), get))
        self.assertIsNone(self.convert(dict(post, body=dict(row, time=3)), get))
        self.assertIsNone(self.convert(dict(post, body=dict(row, status='REJECTED')), get))
        short = dict(post, body={k: v for k, v in row.items() if k != 'cumQuote'})
        self.assertIsNone(self.convert(short, confirm=False))
        self.assertEqual(self.convert(short, get, confirm=False)['remote'], 777)

    def test_short_write_progress(self):
        row = dict(symbol='BTCUSDT', clientOrderId='limit-1', orderId=7, origQty='0.002',
                   price='100000', type='LIMIT', side='BUY', positionSide='BOTH', timeInForce='GTC',
                   reduceOnly=False, status='NEW', executedQty='0', time=1, updateTime=2)
        post = dict(self.post, status=200, body=row, observed_ns=3000000)
        partial = dict(row, status='PARTIALLY_FILLED', executedQty='0.001', cumQuote='100', updateTime=4)
        get = dict(self.get, status=200, body=partial, observed_ns=5000000)
        self.assertNotIn('final', self.convert(post, get))
        for status, qty, amount, lots in [('CANCELED', '0.001', '100', 1), ('FILLED', '0.002', '200', 2)]:
            final = dict(partial, status=status, executedQty=qty, cumQuote=amount)
            proof = self.convert(post, dict(get, body=final))
            self.assertEqual(proof['final']['cumulative'], lots)
            self.assertNotIn('cumQuote', proof['submission']['exchanges'][0]['body'])
        for bad in (dict(updateTime=1), dict(updateTime=5), dict(price='9'), dict(time=2),
                    dict(executedQty='0.0005'), dict(executedQty='0.0010000000000000000000000000000001'), dict(updateTime=None)):
            self.assertIsNone(self.convert(post, dict(get, body=dict(partial, **bad))))
        first = dict(post, body=dict(partial, updateTime=2))
        for bad in (dict(cumQuote='101'), dict(cumQuote='99'), dict(status='NEW', executedQty='0', cumQuote='0'),
                    dict(status='FILLED', executedQty='0.002')):
            self.assertIsNone(self.convert(first, dict(get, body=dict(partial, **bad))))
        # The original offline transport omits these fields on both legs.
        sparse = {k: v for k, v in row.items() if k not in ('time', 'price', 'timeInForce', 'reduceOnly')}
        sparse['cumQuote'] = '0'
        self.assertIsNone(self.convert(dict(post, body=sparse), dict(get, body=sparse)))
        closed = dict(post, body=dict(row, status='CANCELED', cumQuote='0'))
        self.assertIsNone(self.convert(closed, dict(get, body=dict(partial, status='CANCELED'))))
        self.assertIsNone(self.convert(dict(post, observed_ns=2999998), get))

    def test_closed_receipt_atomicity(self):
        with TemporaryDirectory() as tmp:
            _, ticks, wire, adapter, _ = setup(Path(tmp), 'stock', 'failed')
            def decide(*args):
                return {'A': dict(orders=[dict(symbol='X', key='a', qty=2, limit=100)], expires_at=120)}, {}
            def send(attempt):
                capture = SubmissionCapture(attempt, wire.scope, get_confirmed_writes=False)
                params = dict(symbol='X', client_order_id=attempt['oid'], side='buy', type='limit',
                              qty='2', limit_price='100', time_in_force='gtc')
                body = dict(params, id='remote', filled_qty='1', status='canceled',
                            submitted_at='1970-01-01T00:01:00Z', updated_at='1970-01-01T00:01:01Z')
                capture.response(wire.scope, 'POST', '/v2/orders', params, 201, body, 62000000000)
                return capture.finish()
            wire.send = send
            with Host(Path(tmp), 'stock', {'A': (1, decide)}, adapter=adapter) as host:
                p = host.portfolio
                host.tick(60, ticks)
                oid = 'X-60-0'
                self.assertEqual(p.account.pending[oid]['status'], 'UNKNOWN')
                events = list(p.venue.facts(p.account.remote_cursor))
                self.assertEqual([e['kind'] for e in events], ['accept', 'terminal'])
                self.assertEqual(events[1]['cumulative'], 1)
                def history(request):
                    fill = dict(request, kind='fill', allocation_seq=1, fid='f1', qty=1, price='100',
                                fee='0.05', executed_at=60, settle_at=None)
                    return [dict(request, authoritative=True, complete=True, page=1, pages=1, fills=[fill])]
                wire.query_fills = history
                self.assertFalse(p.resume(120))
                self.assertEqual(p.account.pending[oid]['status'], 'AWAITING_FILLS')
                self.assertEqual(p.account.reserved, Decimal('200.10'))
                self.assertEqual(p.recover_fills(oid, 180), 'recovered')
                self.assertEqual(p.account.reserved, 0)
                self.assertEqual(p.account.cash, Decimal('9899.95'))
                receipt = send(events[0]['submission']['attempt'])
                rows = [dict(receipt, delivery=i) for i in (1, 2)]
                wire.reports = lambda after: rows[after:]
                cursor = p.account.remote_cursor
                p.resume(240)
                self.assertEqual(adapter.cut(p.venue)[1], 2)
                self.assertEqual([e['kind'] for e in p.venue.facts(cursor)], ['duplicate', 'duplicate'])
                self.assertEqual(p.account.cash, Decimal('9899.95'))

    def test_equity_working_status(self):
        scope = dict(self.scope, venue='alpaca')
        attempt = dict(self.attempt, **scope, lot_size='1')
        params = dict(symbol='BTCUSDT', client_order_id='limit-1', qty='2', limit_price='100000',
                      side='buy', type='limit', time_in_force='gtc')
        stamp = '1970-01-01T00:00:01Z'
        for status in ('new', 'accepted', 'rejected', 'expired', 'canceled'):
            row = dict(params, id='remote', submitted_at=stamp, updated_at=stamp,
                       extended_hours=False, filled_qty='0', status=status)
            capture = SubmissionCapture(attempt, scope, get_confirmed_writes=False)
            capture.response(scope, 'POST', '/v2/orders', params, 201, row, 1000000000)
            proof = capture.finish()
            if status in ('accepted', 'rejected'):
                self.assertIsNone(proof)
            elif status == 'new':
                self.assertNotIn('final', proof)
            else:
                self.assertEqual(proof['final']['reason'], status)
                self.assertEqual(proof['final']['cumulative'], 0)

    def test_no_inference_or_sensitive_fields(self):
        p, g = self.post, self.get
        for body in ({'status': 'REJECTED'}, {'code': -4116, 'msg': 'Margin insufficient'},
                     {'code': -2019, 'msg': 'Margin insufficient: duplicate'},
                     dict(p['body'], authorization='private')):
            self.assertIsNone(self.convert(dict(p, body=body), g))
        self.assertIsNone(self.convert(dict(p, params=dict(p['params'], signature='private')), g))
        self.scope = dict(self.scope, venue='alpaca', environment='paper')
        self.attempt = dict(self.attempt, **self.scope, lot_size='1')
        post = dict(p, serving_scope=self.scope, path='/v2/orders', status=422,
                    params=dict(symbol='BTCUSDT', client_order_id='limit-1', qty='2', limit_price='100000',
                                side='buy', type='limit', time_in_force='gtc'),
                    body={'code': 42210000, 'message': 'invalid limit price'})
        self.assertIsNotNone(self.convert(post, confirm=False))
        for value in (False, True, 0, 1, None, 'false'):
            params = dict(post['params'], extended_hours=value)
            proof = self.convert(dict(post, params=params), confirm=False)
            self.assertEqual(proof is not None, value is False)
            if proof:
                self.assertIs(proof['evidence']['exchanges'][0]['params']['extended_hours'], False)
        for message in ('invalid limit price: duplicate client_order_id', 'client_order_id must be unique', ''):
            self.assertIsNone(self.convert(dict(post, body=dict(post['body'], message=message)), confirm=False))
        self.assertIsNone(self.convert(dict(post, body=dict(post['body'], code=1)), confirm=False))


class SubmissionRestart(TestCase):
    def test_committed_evidence_and_consumption(self):
        with TemporaryDirectory() as tmp:
            def run(*args):
                return subprocess.run([sys.executable, '-B', str(Path(__file__).resolve()), tmp, *args]).returncode
            for asset, stage in cases():
                with self.subTest(asset=asset, stage=stage):
                    self.assertEqual(run('60', asset, stage), 71)
            for slot in ('120', '180'):
                self.assertEqual(run(slot), 0)


def cases():
    for asset in ('stock', 'perp'):
        for stage in ('staged', 'exchange', 'pool'):
            yield asset, stage
    yield 'perp', 'before_get'
    yield 'perp', 'direct'
    yield 'perp', 'direct_exchange'


def exercise(root, slot, asset, stage):
    root = root / (asset + '-' + stage)
    if slot == 60:
        root.mkdir()
    stock = asset == 'stock'
    _, ticks, wire, adapter, _ = setup(root, asset, 'failed')
    oid = 'X-60-0'
    calls = []

    def decide(m, t, forecast, state, context):
        changes = [[e['seq'], e['kind'], e['oid']] for e in context['order_view']['changes']]
        calls.append(changes)
        state.setdefault('seen', []).extend(changes)
        if t != 60:
            return {}, state
        order = dict(symbol='X', key='entry', qty=2, limit=ticks['X']['price'])
        return {'A': dict(orders=[order], expires_at=120)}, state

    def send(attempt):
        assert slot == 60 and attempt['oid'] == oid
        capture = SubmissionCapture(attempt, wire.scope, get_confirmed_writes=not stock and not stage.startswith('direct'))
        if stock:
            params = dict(symbol='X', client_order_id=oid, qty='2', limit_price='100',
                          type='limit', side='buy', time_in_force='gtc')
            capture.response(wire.scope, 'POST', '/v2/orders', params, 422,
                             dict(code=42210000, message='invalid limit price'), 60000000000)
        else:
            params = dict(symbol='X', newClientOrderId=oid, quantity='0.002', price='100000',
                          side='BUY', type='LIMIT', timeInForce='GTC', positionSide='BOTH',
                          reduceOnly='false', newOrderRespType='RESULT')
            capture.response(wire.scope, 'POST', '/fapi/v1/order', params, 400,
                             dict(code=-2019, msg='Margin insufficient'), 60000000000)
            if stage == 'before_get':
                os._exit(71)
            if not stage.startswith('direct'):
                capture.response(wire.scope, 'GET', '/fapi/v1/order', dict(symbol='X', origClientOrderId=oid),
                                 400, dict(code=-2013, msg='Order does not exist'), 60000000001)
        proof = capture.finish()
        assert proof is not None
        if stage == 'direct':
            os._exit(71)
        return proof

    decide.order_view = True
    wire.send = send
    with Host(root, asset, {'A': (1, decide)}, adapter=adapter) as host:
        p = host.portfolio
        account = p.account
        if slot == 60:
            report, dispatch = p.venue.report, adapter.send

            def record(**event):
                report(**event)
                if stage == 'staged' and event['kind'] == 'not_accepted':
                    os._exit(71)

            def submit(venue, attempt):
                dispatch(venue, attempt)
                if stage in ('exchange', 'direct_exchange'):
                    os._exit(71)

            p.venue.report, adapter.send = record, submit
            host.tick(slot, ticks)
            assert stage == 'pool' and oid not in account.pending
            os._exit(71)

        committed = stage in ('exchange', 'direct_exchange', 'pool')
        records = p.venue.db.execute("SELECT json_array_length(body,'$.proof.evidence.exchanges') "
                                     "FROM reports WHERE json_extract(body,'$.kind')='not_accepted'").fetchall()
        length = 1 if stock or stage == 'direct_exchange' else 2
        assert records == ([(length,)] if committed else [])
        reserve = Decimal('200.10' if stock else '66.78')
        assert account.reserved == (0 if committed and (slot == 180 or stage == 'pool') else reserve)
        ok = host.tick(slot, ticks)
        assert bool(ok) == committed and account.cash == 10000
        assert p.db.execute("SELECT count(*) FROM events WHERE json_extract(body,'$.kind')='sending'").fetchone() == (1,)
        state = account.state['A']['state']
        if committed:
            seen, = state['seen']
            assert seen[1:] == ['not_accepted', oid] and calls == ([[seen]] if slot == 120 else [[]])
            assert not account.reserved and not account.pending and account.decision_time == slot
            assert not host.order_view('A')['changes']
        else:
            assert not calls and not state['seen'] and account.decision_time == 60
            assert account.pending[oid]['status'] == 'UNKNOWN' and account.reserved == reserve


if __name__ == '__main__':
    root, slot, *case = sys.argv[1:]
    for asset, stage in ([case] if case else cases()):
        exercise(Path(root), int(slot), asset, stage)
