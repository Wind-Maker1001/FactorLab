from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from test_synthetic_orders import setup, Host
import json


class MultiIncome(TestCase):
    def test_unproven_order(self):
        for mode in ('directvalid', 'directpre', 'directpost', 'direct', 'directswap', 'directduplicate', 'swap', 'rewrite', 'payment', 'duplicate', 'forced', 'separate'):
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                self.multiple(Path(tmp), mode)

    def test_single_execution_cut(self):
        for stamp in (149, 150, 151):
            for claimed in (13, 15):
                with self.subTest(stamp=stamp, claimed=claimed), TemporaryDirectory() as tmp:
                    self.multiple(Path(tmp), 'single', stamp, claimed)

    def test_late_rank_after_posting(self):
        for stamp in (95, 96):
            with self.subTest(stamp=stamp), TemporaryDirectory() as tmp:
                self.multiple(Path(tmp), 'late', stamp)

    def multiple(self, root, mode, stamp=150, claimed=None):
        late = mode == 'late'
        symbols = dict(a='X', b='Y', c='Y') if late else dict(a='X', b='X')
        _, ticks, w, adapter, _ = setup(root, 'perp', 'failed')
        rows, executions, accepted, live, payments, ranks = [], {}, {}, {}, [], {}
        calls, sent = [], []
        def decide(m, t, f, state, context):
            k = context['instance']
            calls.append((t, k))
            if t == 60:
                return {k: dict(orders=[dict(symbol=symbols[k], key='entry', qty=10, limit=100000)], expires_at=120)}, {}
            return {}, {}
        decide.order_view = True
        def host():
            return Host(root, 'perp', {k: (1, decide) for k in symbols}, adapter=adapter)
        def send(req):
            oid = req['oid']
            self.assertFalse(req['reduce_only'])
            sent.append(oid)
            identity = accepted[oid] = dict(symbol=oid[0], remote=10 + len(sent))
            live[oid] = dict(identity, qty=10, filled=0, limit='100000.0', reduce_only=False, tif='GTC')
            return dict(w.scope, **identity, oid=oid, accepted_at=60, kind='accept')
        def push(event):
            rows.append(dict(event, delivery=len(rows)+1))
        def fill(oid, fid, n, stamp, rank):
            fact = executions[fid] = dict(accepted[oid], oid=oid, qty=n, price='100000', fee=str(D('.05')*n),
                                          executed_at=stamp, settle_at=None, allocation_seq=rank)
            push(dict(w.scope, **fact, kind='fill', fid=fid))
        def snapshot(challenge):
            return dict(w.opening_snapshot(challenge), cash=cash, through=len(rows), acceptances=accepted,
                        open_orders=live, positions=positions if late else ({'X': position} if position else {}), executions=executions,
                        funding_income=payments)
        w.send = send
        w.account_snapshot = snapshot
        w.reports = lambda after: rows[after:]
        w.query_fills = lambda req: [dict(req, authoritative=True, complete=True, page=1, pages=1,
            fills=[dict(w.scope, **f, kind='fill', fid=fid) for fid, f in executions.items() if f['oid']==req['oid']])]
        w.query_funding = lambda req: dict(req, authoritative=True, complete=True, account_lifetime=True,
                                           payments=payments*2, fill_ranks=ranks)
        cash, position = '10000', 0
        if late:
            from funding_audit import inspect_portfolio
            from funding_snapshot import funding_snapshot

            positions = {}
            def payment(symbol, identity, t, qty):
                row = dict(w.scope, symbol=symbol, id=identity, time=t * 1000, position=qty,
                           mark='100000', asset='USDT', rate='.001', amount=str(-D('.10') * qty))
                payments.append(row)
                push(dict(row, kind='funding'))

            with host() as h:
                self.assertTrue(h.tick(60, ticks))
            x, y, z = sorted(sent)
            for oid, fid, executed in ((x, 'x1', 70), (y, 'y1', 75)):
                fill(oid, fid, 8, executed, 1)
                live[oid].update(qty=2, filled=8)
            positions.update(X=8, Y=8)
            payment('X', 'old', 90, 8)
            payment('Y', 'old', 95, 8)
            cash = '9997.60'
            for t in (120, 180, 240, 300):
                if t == 180:
                    fill(x, 'x2', 2, 150, 2)
                    del live[x]
                    positions['X'] = 10
                    payment('X', 'cut', 151, 10)
                    cash = '9996.50'
                if t == 240:
                    fill(z, 'y2', 2, stamp, 1)
                    ranks['y2'] = 1
                    live[z].update(qty=8, filled=2)
                    positions['Y'] = 10
                    cash = '9996.40'
                calls.clear()
                blocked = t >= 240 and stamp == 95
                with host() as h:
                    self.assertEqual(h.tick(t, ticks), not blocked)
                    self.assertEqual(len(calls), 0 if blocked else 3)
                    p = h.portfolio
                    self.assertEqual(p.account.cash, D(cash))
                    posted = p.db.execute(
                        "SELECT body FROM events WHERE json_extract(body,'$.kind')='funding' ORDER BY seq"
                    ).fetchall()
                    self.assertEqual(len(posted), 2 if t == 120 else 3)
                    if t == 180:
                        original = posted
                    elif t >= 240:
                        self.assertEqual(posted, original)
                    result = inspect_portfolio(p)
                    with funding_snapshot(p) as read:
                        self.assertEqual(read(), result)
                    self.assertTrue(result['matched'])
                    detail, = [d for d in result['details'] if d['symbol'] == 'Y']
                    self.assertEqual((detail['raw'], detail['receipts'], detail['postings']), (1, 1, 1))
                    self.assertEqual(detail['unresolved'], int(blocked))
                    p.checkpoint()
            return
        with host() as h:
            self.assertTrue(h.tick(60, ticks))
            a,b = sent
            fill(a,'a',8,70,1)
            fill(b,'b',5,75,1)
            live[a].update(qty=2, filled=8)
            live[b].update(qty=5, filled=5)
            position, cash = 13, '9999.35'
            self.assertTrue(h.tick(120,ticks))
            calls.clear()
            fill(a, 'left', 2, stamp, 2)
            if mode == 'single':
                push(dict(w.scope, **accepted[b], oid=b, kind='terminal', reason='canceled', ended_at=155,
                          authoritative=True, final_cumulative=True, cumulative=5))
                live.clear()
                position, cash = 15, '9997.30'
                payment = dict(w.scope, symbol='X', asset='USDT', id='s1', time=150000, mark='100000',
                               rate='.0015' if claimed == 13 else '.0013', position=claimed, amount='-1.95')
                if stamp == 150:
                    ranks['left'] = 4 if claimed == 13 else 1
                    payment['exchange_rank'] = 3
                payments.append(payment)
                expected = (stamp, claimed) in ((149, 15), (151, 13))

                def check(current, t):
                    self.assertEqual(current.tick(t, ticks), expected)
                    self.assertEqual(len(calls), 2 if expected else 0)
                    calls.clear()
                    p = current.portfolio
                    self.assertEqual(p.account.cash, D(cash if expected else '9999.25'))
                    shares = [json.loads(body)['allocations'] for body, in p.db.execute(
                        "SELECT body FROM events WHERE json_extract(body,'$.kind')='funding'"
                    )]
                    split = {k: -D('1.95') * q / claimed for k, q in [('a', claimed - 5), ('b', 5)]}
                    self.assertEqual([{k: D(v) for k, v in row.items()} for row in shares],
                                     [split] if expected else [])

                check(h, 180)
            else:
                fill(b, 'right', 2, 150, 2)
                push(dict(w.scope, **accepted[b], oid=b, kind='terminal', reason='canceled', ended_at=155,
                          authoritative=True, final_cumulative=True, cumulative=7))
                live.clear()
                position = 17
                same = mode not in ('direct','directswap')
                payment = dict(w.scope, symbol='X',asset='USDT',id='s1',time=151000 if mode=='separate' else 150000,mark='100000',rate='.001',
                               position=17 if same else 15,amount='-1.70' if same else '-1.50',exchange_rank=3)
                cash = '9997.45' if same else '9997.65'
                payments.append(payment)
                ranks['left'] = 1
                if mode in ('directvalid', 'directpost'):
                    ranks['right'] = 2
                if mode in ('directpre', 'directpost'):
                    if mode == 'directpre':
                        ranks.update(left=4, right=5)
                        payment.update(position=13, rate='.0017')
                    else:
                        payment.update(rate='.0013')
                    payment['amount'] = '-2.21'
                    cash = '9996.94'
                if mode == 'direct':
                    ranks['right'] = 4
                if mode == 'directswap':
                    ranks.update(left=4, right=1)
                if mode == 'directduplicate':
                    ranks['right'] = 1
                if mode == 'separate':
                    ranks.clear()
                self.assertEqual(h.tick(180,ticks), mode == 'separate')
                if mode != 'separate':
                    self.assertEqual(calls, [])
                    self.assertEqual(h.portfolio.account.cash, D('9999.15'))
                    if mode == 'directvalid':
                        from funding_audit import inspect_portfolio
                        from funding_snapshot import funding_snapshot

                        p = h.portfolio
                        prior = inspect_portfolio(p)['wallet']
                        self.assertEqual(prior['status'], 'unposted')
                        self.assertEqual((prior['unposted_count'], D(prior['unposted_net'])), (1, D('-1.70')))
                        with funding_snapshot(p) as frozen:
                            cash = str(D(cash) + D('7.25'))
                            self.assertFalse(p.resume(180))
                            current = inspect_portfolio(p)['wallet']
                            self.assertEqual(current['status'], 'difference')
                            self.assertEqual(D(current['delta']), D('7.25'))
                            self.assertNotEqual(current['account_cut'], prior['account_cut'])
                            self.assertEqual(frozen()['wallet'], prior)
                            query = w.query_funding
                            w.query_funding = lambda req: dict(query(req), account_cut=prior['account_cut'])
                            self.assertFalse(p.resume(180))
                            self.assertEqual(inspect_portfolio(p)['wallet'], {'status': 'unchecked'})
                            self.assertEqual(frozen()['wallet'], prior)
                            w.query_funding = query
                            cash = str(D(cash) - D('7.25'))
                    self.assertFalse(h.portfolio.resume(181))
                    notices = h.portfolio.db.execute("SELECT body FROM events WHERE json_extract(body,'$.partial_ranks') IS NOT NULL").fetchall()
                    self.assertEqual([json.loads(body)['partial_ranks'] for body, in notices], [] if mode=='directduplicate' else [ranks])
                calls.clear()
        with host() as h:
            if mode == 'directvalid':
                with funding_snapshot(h.portfolio) as read:
                    self.assertEqual(read()['wallet'], {'status': 'unchecked'})
            if mode == 'single':
                check(h, 240)
                return
            if mode != 'separate' and not mode.startswith('direct'):
                ranks['right'] = 2
            if mode == 'swap':
                ranks.update(left=2, right=1)
            if mode == 'rewrite':
                ranks['left'] = 0
            if mode == 'payment':
                payment['exchange_rank'] = 4
            if mode == 'duplicate':
                ranks['right'] = 1
            ok = mode == 'separate'
            self.assertEqual(h.tick(240,ticks), ok)
            p = h.portfolio
            self.assertEqual(len(calls), 2 if ok else 0)
            self.assertEqual(p.account.cash, D(cash if ok else '9999.15'))
            self.assertEqual(p.account.flows['a'], D('-1001.50' if ok else '-1000.50'))
            self.assertEqual(p.account.flows['b'], D('-701.05' if ok else '-700.35'))
            self.assertEqual(p.db.execute("SELECT count(*) FROM events WHERE json_extract(body,'$.kind')='funding'").fetchone()[0], int(ok))
            self.assertEqual(len(sent), 2)
