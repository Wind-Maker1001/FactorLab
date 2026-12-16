from pathlib import Path
from tempfile import TemporaryDirectory
from test_external_execution import session
from unittest import TestCase
from unittest.mock import patch
from decimal import Decimal as D


def unexpected(*args):
    raise AssertionError("unexpected dispatch")


def run(root, asset, mode, phase):
    h, t, w = session(Path(root), asset)
    queries = []
    calls = []
    unit = D("100.05" if asset == "stock" else "33.39")
    first, second = w.history
    second.update(executed_at=61, fee="0.03", price="98" if asset == "stock" else "98000")
    history = [dict(x, settle_at=None) for x in w.history]

    def query(req):
        queries.append(req["oid"])
        return [dict(req, page=1, pages=1, complete=True, authoritative=True, fills=history)]

    w.query_fills = query
    direct = mode.startswith("cancel")
    partial = mode.endswith("one")
    valid = mode.endswith("valid")
    total = 2 if valid else int(partial)
    end = dict(w.end, cumulative=total, reason="canceled")
    with h:
        p = h.portfolio
        a = p.account
        if phase == "seed":
            assert h.tick(60, t)
        w.send = unexpected

        def cancel(req):
            assert phase == "seed"
            calls.append(req["oid"])
            if partial:
                w.add(first)
            return end

        w.cancel = cancel
        if phase == "seed":
            if direct:
                if valid:
                    p.cancel("X-60", 63)
                else:
                    try:
                        p.cancel("X-60", 63)
                    except ValueError as exc:
                        assert "conflict" in str(exc)
                    else:
                        raise AssertionError(mode)
                assert calls == ["X-60"]
            else:
                if partial:
                    w.add(first)
                w.add(end)
                assert p.reconcile(64) == valid
            assert queries and a.position("X") == int(partial and direct)
            assert a.reserved == unit * (2 - int(partial and direct))
            assert a.pending["X-60"]["status"] == ("AWAITING_FILLS" if valid else "LIVE")
            assert p.venue.db.execute(
                "select count(*) from reports where json_extract(body,'$.kind')='terminal'"
            ).fetchone()[0] == int(valid)
            p.checkpoint()
            return
        w.cancel = unexpected
        if direct:
            if partial:
                w.add(first)
            if not valid:
                w.query_cancel = lambda req: dict(end, **req)
                assert p.recover_cancel("X-60", 65) == "conflict"
                w.query_cancel = lambda req: dict(w.end, **req)
                assert p.recover_cancel("X-60", 66) == "terminal"
        else:
            if partial:
                w.add(first)
            w.add(w.end)
        assert p.reconcile(67) == (mode != "pushone") and a.pending["X-60"]["status"] == "AWAITING_FILLS"
        w.add(*history[int(partial) :])
        assert (
            p.reconcile(68)
            and not a.pending
            and a.position("X") == 2
            and a.fees == D(".08")
            and not a.reserved
        )
        assert not calls


class TerminalProof(TestCase):
    def test_correction(self):
        for asset in ("stock", "perp"):
            for mode in ("pushzero", "pushone", "cancelzero", "cancelone", "pushvalid", "cancelvalid"):
                with self.subTest(asset=asset, mode=mode), TemporaryDirectory() as root:
                    for phase in ("seed", "restart"):
                        run(root, asset, mode, phase)

    def test_empty_requires_complete_current_history(self):
        for asset in ("stock", "perp"):
            for branch in ("push", "cancel", "recover"):
                with self.subTest(asset=asset, branch=branch), TemporaryDirectory() as root:
                    h, t, w = session(Path(root), asset)
                    with h:
                        self.assertTrue(h.tick(60, t))
                        p = h.portfolio
                        tail = p.venue.report_tail
                        reserved = p.account.reserved
                        end = dict(w.end, cumulative=0, reason="canceled")
                        w.send = self.fail

                        def query(req):
                            self.assertFalse(p.db.in_transaction or p.venue.db.in_transaction)
                            if proof == "missing":
                                return None
                            if proof == "switch":
                                w.generation += 1
                            return [
                                dict(
                                    req,
                                    page=1,
                                    pages=1,
                                    complete=proof != "late",
                                    authoritative=True,
                                    fills=[],
                                )
                            ]

                        w.query_fills = query
                        w.query_cancel = lambda req: dict(end, **req)
                        if branch == "push":
                            w.add(end)
                        else:
                            proof = "switch"
                            w.cancel = lambda req: end if branch == "cancel" else None
                            p.cancel("X-60", 61)
                            w.cancel = self.fail
                            self.assertEqual(p.venue.report_tail, tail)
                        for proof in ("missing", "late", "switch"):
                            if branch == "push":
                                self.assertFalse(p.reconcile(62))
                            else:
                                self.assertEqual(p.recover_cancel("X-60", 62), "unavailable")
                            self.assertEqual((p.venue.report_tail, p.account.reserved), (tail, reserved))
                        proof = "empty"
                        if branch == "push":
                            self.assertTrue(p.reconcile(63))
                        else:
                            self.assertEqual(p.recover_cancel("X-60", 63), "terminal")
                        self.assertFalse(p.account.pending)

    def test_committed_terminal_rechecks_history(self):
        for asset in ("stock", "perp"):
            with self.subTest(asset=asset), TemporaryDirectory() as root:
                h, t, w = session(Path(root), asset)
                with h:
                    self.assertTrue(h.tick(60, t))
                    p = h.portfolio
                    reserved = p.account.reserved
                    p.checkpoint()
                    w.add(w.end)
                    with patch.object(p, "append_many", side_effect=InterruptedError), self.assertRaises(
                        InterruptedError
                    ):
                        p.reconcile(63)
                h, _, w = session(Path(root), asset)
                with h:
                    p = h.portfolio
                    w.send = w.cancel = self.fail
                    w.add(w.end)
                    history = w.history
                    for w.history in ([], history[:1]):
                        self.assertFalse(p.reconcile(64))
                        self.assertEqual(p.account.pending["X-60"]["status"], "LIVE")
                        self.assertEqual(p.account.reserved, reserved)
                    w.history = history
                    self.assertTrue(p.reconcile(65))
                    self.assertEqual(p.account.pending["X-60"]["status"], "AWAITING_FILLS")

    def test_disputed_response(self):
        for asset in ('stock','perp'):
            for branch in ('push','prefix','cancel','recover'):
                with self.subTest(asset=asset,branch=branch),TemporaryDirectory() as root:
                    h,t,w=session(Path(root),asset)
                    with h:
                        self.assertTrue(h.tick(60,t))
                        p=h.portfolio
                        oid='X-60'
                        end=dict(w.end,cumulative=0,reason='canceled')
                        if branch=='prefix':
                            w.add(w.fill)
                            self.assertTrue(p.reconcile(61))
                            w.history[0]['fee']='0.03'
                            end['cumulative']=1
                        tail=p.venue.report_tail
                        if branch in ('push','prefix'):
                            w.add(end)
                            self.assertFalse(p.reconcile(62))
                        else:
                            history=w.query_fills
                            def change(req):
                                w.query_fills=history
                                return [dict(req,page=1,pages=1,complete=True,authoritative=True,fills=[])]
                            w.cancel=lambda req:end if branch=='cancel' else None
                            w.query_fills=change
                            p.cancel(oid,62)
                            if branch=='recover':
                                w.query_cancel=lambda req:dict(end,**req)
                                self.assertEqual(p.recover_cancel(oid,63),'unavailable')
                            self.assertIn('cancel_id',p.account.pending[oid])
                        self.assertEqual(p.venue.report_tail,tail)
                        self.assertTrue(p.venue.db.execute("SELECT 1 FROM disputed WHERE json_extract(body,'$.kind')='terminal'").fetchone())
                        p.checkpoint()
                    h,_,w=session(Path(root),asset)
                    with h:
                        p=h.portfolio
                        w.send=w.cancel=self.fail
                        if branch=='prefix':w.add(w.fill)
                        w.add(w.ack)
                        self.assertFalse(p.reconcile(64))
                        if branch in ('cancel', 'recover'):
                            # Direct responses occupy no feed slot. The ACK cannot resolve the attempt.
                            self.assertEqual(p.venue.report_tail, tail + 1)
                            self.assertIn('cancel_id', p.account.pending[oid])
                            self.assertEqual(p.venue.db.execute('SELECT sum(done) FROM disputed').fetchone()[0], 0)
                        else:
                            self.assertEqual(p.venue.report_tail, tail)
                            w.rows.pop()
                        if branch!='prefix':w.add(w.fill)
                        w.add(w.history[1],w.end,w.fill,w.history[1])
                        self.assertTrue(p.reconcile(65))
                        self.assertEqual(p.account.position('X'),2)
                        self.assertFalse(p.account.pending)

    def test_disputed_slot_requires_new_fact(self):
        for asset in ('stock','perp'):
            for mode in ('duplicate','terminal','short','consumed','mixed','ack'):
                with self.subTest(asset=asset,mode=mode), TemporaryDirectory() as root:
                    h,t,w=session(Path(root),asset)
                    with h:
                        self.assertTrue(h.tick(60,t))
                        p=h.portfolio
                        first,second=w.history
                        if mode=='ack':w.add(w.ack)
                        if mode not in ('consumed','mixed','ack'):
                            w.add(first)
                            if mode=='terminal':w.add(w.end)
                            self.assertTrue(p.reconcile(61))
                        before=p._adapter.cut(p.venue)[1]
                        query=w.query_fills
                        w.query_fills=lambda _:None
                        if mode in ('consumed','mixed','ack'):w.add(first)
                        if mode!='consumed':w.add(second)
                        self.assertFalse(p.reconcile(62))
                        w.query_fills=query
                        if mode=='consumed':
                            self.assertFalse(p.reconcile(63))
                            self.assertEqual(p.account.position('X'),1)
                            before+=1
                        if mode=='ack':
                            self.assertEqual(p.venue.db.execute('SELECT done FROM disputed WHERE delivery=1').fetchone(),(1,))
                        p.checkpoint()
                    h,_,w=session(Path(root),asset)
                    with h:
                        p=h.portfolio
                        w.send=w.cancel=w.account_snapshot=self.fail
                        first,second=w.history
                        if mode=='ack':w.add(w.ack)
                        w.add(first)
                        if mode=='terminal':w.add(w.end)
                        if mode in ('short','consumed'):w.history=[first]
                        if mode not in ('consumed','ack'):
                            w.add(w.end if mode=='terminal' else first)
                            if mode=='mixed':w.add(second)
                        if mode!='ack':
                            self.assertFalse(p.resume(64))
                            self.assertEqual(p._adapter.cut(p.venue)[1],before)
                            self.assertEqual(p.venue.db.execute('SELECT sum(done) FROM disputed').fetchone(),(0,))
                        w.history=[first,second]
                        w.rows.clear()
                        if mode=='ack':w.add(w.ack)
                        w.add(first)
                        if mode=='terminal':w.add(w.end)
                        w.add(second)
                        self.assertTrue(p.reconcile(65))
                        self.assertEqual(p.account.position('X'),2)
                        self.assertEqual(p.venue.db.execute('SELECT count(*) FROM disputed WHERE done=0').fetchone(),(0,))
