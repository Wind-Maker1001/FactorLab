from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.portfolio import Portfolio
from test_synthetic_orders import setup


class TerminalIngress(TestCase):
    def test_external_history_index(self):
        from test_external_execution import session
        for asset in ('stock', 'perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root/'local').mkdir()
                with Portfolio(root/'local', asset) as local:
                    self.assertNotIn('closed_oid', {row[1] for row in local.db.execute('PRAGMA index_list(events)')})
                host, ticks, wire = session(root, asset)
                with host:
                    self.assertTrue(host.tick(60, ticks))
                    p = host.portfolio
                    wire.history = wire.history[:1]
                    wire.add(wire.fill, dict(wire.end, cumulative=1, reason='canceled'))
                    self.assertTrue(p.reconcile(63))
                    p.checkpoint()
                    p.db.execute('DROP INDEX closed_oid')
                    version = p.db.execute('PRAGMA schema_version').fetchone()[0]
                    state = p.dump()
                for _ in range(2):
                    with Portfolio(root, asset, adapter=p._adapter) as reopened:
                        self.assertEqual(reopened.db.execute('PRAGMA schema_version').fetchone()[0], version+1)
                        self.assertEqual(reopened._closed_quantities({'X-60'}), {'X-60':1})
                        self.assertEqual(reopened.dump(), state)

    def test_unapplied_prefix_and_atomic_replay(self):
        for asset in ('stock', 'perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                root = Path(tmp)
                _, ticks, wire, adapter, _ = setup(root, asset, 'ok')
                ticks = dict(X=ticks['X'], Y=ticks['X'])
                orders, history, rows = {}, {}, []
                wire.reports = lambda after: rows[after:]
                wire.account_snapshot = lambda token: dict(wire.opening_snapshot(token),
                                                           open_orders=orders, acceptances=history)
                def send(req):
                    oid = req['oid']
                    remote = oid+'-r' if asset == 'stock' else 10+len(history)
                    history[oid] = dict(remote=remote, symbol=req['symbol'])
                    orders[oid] = dict(history[oid], filled=0, **{k:req[k] for k in ('qty','limit','tif','reduce_only')})
                    return dict(wire.scope, **history[oid], oid=oid, kind='accept', accepted_at=60)
                wire.send = send
                def add(*events):
                    for event in events:
                        rows.append(dict(event, delivery=len(rows)+1))
                def fill(s):
                    oid = s+'-60'
                    return dict(wire.scope, **history[oid], oid=oid, kind='fill', allocation_seq=1, fid=s, qty=1,
                                executed_at=61, price=str(ticks[s]['price']), fee='0.05')
                def end(s, cumulative):
                    oid = s+'-60'
                    return dict(wire.scope, **history[oid], oid=oid, kind='terminal', cumulative=cumulative,
                                reason='canceled', ended_at=62, authoritative=True, final_cumulative=True)
                with Portfolio(root, asset, adapter=adapter) as p:
                    self.assertTrue(p.minute(60, ticks, {'X':{'A':3}, 'Y':{'B':2}}))
                    wire.send = wire.cancel = self.fail
                    p.checkpoint()
                    cursor = p.account.remote_cursor
                    reserve = p.account.reserved
                    def query(req):
                        s = req['symbol']
                        facts = [dict(fill(s), settle_at=None)]
                        if s == 'X':
                            facts.append(dict(facts[0], allocation_seq=2, fid='late'))
                        return [dict(req, page=1, pages=1, complete=True, authoritative=True, fills=facts)]
                    wire.query_fills = query
                    add(fill('X'))
                    with patch.object(p, 'append_many', side_effect=InterruptedError), self.assertRaises(InterruptedError):
                        p.reconcile(61)
                    self.assertEqual(p.venue.report_tail, cursor+1)
                with Portfolio(root, asset, adapter=adapter) as p:
                    add(fill('Y'), fill('X'), end('Y', 1), end('X', 0))
                    for bad in (end('X', 0), end('X', 4), dict(end('X', 1), final_cumulative=False)):
                        rows[-1] = dict(bad, delivery=5)
                        with self.assertRaises(ValueError):
                            p.reconcile(62)
                        self.assertEqual((p.account.remote_cursor, p.venue.report_tail, adapter.cut(p.venue)[1]),
                                         (cursor, cursor+1, 1))
                        self.assertEqual(p.account.reserved, reserve)
                        self.assertFalse(p.account.positions)
                    rows[-1] = dict(end('X', 2), delivery=5)
                    add(end('X', 3))
                    with self.assertRaisesRegex(ValueError, 'conflicting final'):
                        p.reconcile(63)
                    self.assertEqual(adapter.cut(p.venue)[1], 1)
                    self.assertEqual((p.account.remote_cursor, p.venue.report_tail), (cursor, cursor+1))
                    self.assertEqual(p.account.reserved, reserve)
                    self.assertFalse(p.account.positions)
                with Portfolio(root, asset, adapter=adapter) as p:
                    rows[-1] = dict(end('X', 2), delivery=6)
                    add(*([fill('Y')]*256), dict(fill('X'), allocation_seq=2, fid='late'), end('X', 2), end('Y', 1))
                    self.assertTrue(p.reconcile(64))
                    self.assertEqual(adapter.cut(p.venue)[1], len(rows))
                    self.assertEqual(p.account.remote_cursor, cursor+len(rows))
                    self.assertEqual(p.account.positions, {'X':{'A':2}, 'Y':{'B':1}})
                    self.assertEqual(str(p.account.fees), '0.15')
                    self.assertFalse(p.account.reserved)
                    self.assertFalse(p.account.pending)
                    add(end('Y', 2))
                    with self.assertRaisesRegex(ValueError, 'conflicting closed'):
                        p.reconcile(65)
                    self.assertEqual(adapter.cut(p.venue)[1], len(rows)-1)
                    rows.pop()
                    add(end('X', 2), end('Y', 1), end('Y', 1))
                    before = p.account.remote_cursor
                    with patch.object(p, '_closed_quantities', wraps=p._closed_quantities) as read:
                        self.assertTrue(p.reconcile(66))
                        read.assert_not_called()
                    self.assertEqual([e['kind'] for e in p.venue.facts(before)], ['duplicate'] * 3)
                    self.assertEqual((p.account.remote_cursor, adapter.cut(p.venue)[1]), (before+3, len(rows)))
                    self.assertEqual(p.account.positions, {'X':{'A':2}, 'Y':{'B':1}})
                    self.assertEqual(str(p.account.fees), '0.15')
                    cut = p.account.remote_cursor
                    def replay():
                        for i in range(1, 258):
                            yield dict(end('X', 2), seq=cut+i)
                    self.assertEqual(p._project_reports(replay()), cut+257)
                    def conflict():
                        yield dict(end('X', 1), seq=cut+1)
                        for i in range(2, 257):
                            yield dict(end('X', 2), seq=cut+i)
                        self.fail('read past conflicting page')
                    with self.assertRaisesRegex(ValueError, 'conflicting closed'):
                        p._project_reports(conflict(), final=True)
                    with p.db:
                        p.db.execute("DELETE FROM events WHERE json_extract(body,'$.oid')='Y-60'")
                    cut = p.account.remote_cursor
                    add(end('X', 2), end('Y', 0))
                    with self.assertRaisesRegex(ValueError, 'conflicting closed'):
                        p.reconcile(67)
                    self.assertEqual((p.account.remote_cursor, p.venue.report_tail), (cut, cut))
                    self.assertEqual(adapter.cut(p.venue)[1], len(rows)-2)

    def test_direct_cancel_racing_fill(self):
        from test_external_execution import session
        for asset in ('stock', 'perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                h, ticks, wire = session(Path(tmp), asset)
                with h:
                    self.assertTrue(h.tick(60, ticks))
                    p = h.portfolio
                    def cancel(req):
                        wire.add(wire.fill)
                        return dict(wire.end, cumulative=0, reason='canceled')
                    wire.cancel = cancel
                    with self.assertRaisesRegex(ValueError, 'conflict'):
                        p.cancel('X-60', 63)
                    wire.cancel = wire.send = self.fail
                    p.cancel('X-60', 64)
                    self.assertEqual(p.account.position('X'), 1)
                    self.assertIn('cancel_id', p.account.pending['X-60'])
                    second = wire.history.pop()
                    wire.add(dict(wire.end, cumulative=1, reason='canceled'))
                    self.assertFalse(p.reconcile(65))
                    wire.history.append(second)
                    wire.rows.pop()
                    wire.add(second, wire.end)
                    self.assertTrue(p.reconcile(66))
                    self.assertFalse(p.account.pending)
    def test_allocation_sequence_during_cancel(self):
        from test_external_execution import session
        for asset in ('stock', 'perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                h, ticks, wire = session(Path(tmp), asset)
                with h:
                    self.assertTrue(h.tick(60, ticks))
                    p = h.portfolio
                    second = dict(wire.fill, fid='7', allocation_seq=2)
                    wire.history[1] = dict(second)
                    def cancel(req):
                        wire.add(second)
                        return wire.end
                    wire.cancel = cancel
                    tail = p.venue.report_tail
                    with self.assertRaisesRegex(ValueError, 'allocation order'):
                        p.cancel('X-60', 63)
                    wire.cancel = wire.send = self.fail
                    for bad in (None, True, 0, 2):
                        wire.rows.clear()
                        wire.add(wire.fill, dict(wire.fill, allocation_seq=bad))
                        with self.assertRaises(ValueError):
                            p.reconcile(64)
                        self.assertEqual(p.venue.report_tail, tail)
                        self.assertEqual(p.account.position('X'), 0)
                    wire.rows.clear()
                    wire.add(wire.fill, wire.fill, second, wire.end)
                    self.assertTrue(p.reconcile(65))
                    self.assertEqual(p.account.position('X'), 2)
