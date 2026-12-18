import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fl2.host import Host


def ticks(volume):
    return {'X': dict(price=100, volume=volume, tradable=True)}


def strategy(asset, now, forecast, state, config):
    owner = config['instance']
    state.setdefault('slots', []).append(now)
    return {owner: dict(symbol='X', quantity=3 if owner=='A' else 2, expires_at=now+60)}, state


INSTALLED = {'A': (1, strategy), 'B': (1, strategy)}


def comparable(p):
    # Independently created synthetic venues issue different UUIDs.
    facts = list(p.venue.facts(0))
    for field in ('remote','fid'):
        ids = {}
        for event in facts:
            if field in event:
                event[field] = ids.setdefault(event[field],len(ids))
    return json.loads(p.dump()), facts


def crash(point):
    with Host(Path.cwd(), 'stock', INSTALLED) as host:
        p = host.portfolio
        if point == 'decision':
            append = p.append
            def stop(event):
                append(event)
                if event['kind']=='decision':
                    os._exit(37)
            p.append = stop
        host.tick(60, ticks(5))
        if point == 'fill':
            p.checkpoint()
            p.venue.trade(120,ticks(5))
            os._exit(37)


class Continuous(unittest.TestCase):
    def directory(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name)

    def finish(self, root):
        calls = []
        def observe(*args):
            calls.append(args[1])
            return strategy(*args)
        with Host(root,'stock',{'A':(1,observe),'B':(1,observe)}) as h:
            self.assertFalse(h.tick(60,ticks(5)))
            self.assertEqual(calls,[])
            self.assertTrue(h.tick(120,ticks(5)))
            self.assertFalse(h.tick(120,ticks(5)))
            self.assertTrue(h.tick(180,ticks(5)))
            self.assertEqual(calls,[120,120,180,180])
            p=h.portfolio
            self.assertEqual(p.account.positions, {'X':{'A':3,'B':2}})
            self.assertEqual(p.account.count,1)
            self.assertEqual(p.account.reserved,0)
            self.assertEqual(p.account.decision_time,180)
            return comparable(p)

    def test_preview_across_dispatch_cut(self):
        from fl2.host import retirement_preview, status
        from unittest.mock import patch
        for asset, price in [('stock', 100), ('perp', 100000)]:
            for cut in ('unknown', 'accepted', 'expired'):
                with self.subTest(asset=asset, cut=cut):
                    root = self.directory()
                    def decide(asset, now, forecast, state, config):
                        owner = config['instance']
                        order = dict(symbol='X', key=str(now), qty=2, limit=price if now == 120 else price // 2)
                        return {owner: dict(orders=[order], expires_at=now + 60)}, state
                    installed = {owner: (1, decide) for owner in 'AB'}
                    row = {'X': dict(price=price, volume=1, tradable=True)}
                    with Host(root, asset, installed) as h:
                        self.assertTrue(h.tick(60, row, due={'B'}))
                        p = h.portfolio
                        old, = p.account.pending
                        prior = p.account.reserved
                        append = p.append
                        def stop(event):
                            append(event)
                            if event['kind'] == 'decision':
                                raise InterruptedError
                        with patch.object(p, 'append', stop), self.assertRaises(InterruptedError):
                            h.tick(120, row)
                        _, a, b = p.account.pending
                        unit = (p.account.reserved - prior) / 4
                        def check(first, second, reserve):
                            before = status(root, asset)
                            report = retirement_preview(root, asset, before['simulation_id'], 120, [a, b])
                            self.assertEqual(report['seq'], before['seq'])
                            self.assertEqual(report['ready'], first != 'NOT_PROVEN_UNSENT')
                            self.assertEqual([report['children'][k]['evidence'] for k in (a, b)], [first, second])
                            self.assertEqual(report['children'][a]['owners'], {'A': 2})
                            self.assertEqual(report['children'][b]['owners'], {'B': 2})
                            self.assertEqual(before['pending'][old]['reserved'], str(prior))
                            self.assertEqual(before['account']['reserved'], str(prior + reserve))
                            self.assertEqual(status(root, asset), before)
                        ready, blocked, retired = 'CONFIRMED_UNSENT', 'NOT_PROVEN_UNSENT', 'LOCALLY_RETIRED'
                        check(ready, ready, 4 * unit)
                        with self.assertRaises(ValueError):
                            retirement_preview(root, asset, p.account.simulation_id, 120, [old, b])
                        if cut == 'expired':
                            self.assertTrue(p.resume(180))
                            check(retired, retired, 0)
                        else:
                            with self.assertRaises(InterruptedError):
                                p.restart(p.venue, 121, stop=cut)
                            check(blocked, ready, 4 * unit)
                            p.halt(122)
                            if cut == 'accepted':
                                p.venue.trade(123, row)
                            check(blocked, retired, 2 * unit)
                        p.checkpoint()
                    with Host(root, asset, installed) as h:
                        p = h.portfolio
                        if cut == 'accepted':
                            self.assertTrue(p.reconcile(124))
                            self.assertEqual(p.account.positions['X'], {'A': 1})
                            check(blocked, retired, unit)
                            p.clear_halt(125)
                            p.cancel(a, 126)
                        elif cut == 'unknown':
                            p.clear_halt(125)
                            self.assertTrue(p.resume(126))
                        check(retired if cut == 'expired' else blocked, retired, 0)
                        self.assertEqual(list(p.account.pending), [old])
                        p.checkpoint()
                    check(retired if cut == 'expired' else blocked, retired, 0)

    def test_retirement_preview(self):
        from fl2.operations import invoke
        def decide(asset, now, forecast, state, config):
            order = dict(symbol='X', key='entry', qty=2, limit=price)
            return {config['instance']: dict(orders=[order], expires_at=120)}, state
        installed = {k: (1, decide) for k in 'AB'}
        for asset, price in [('stock', 100), ('perp', 100000)]:
            with self.subTest(asset=asset):
                root = self.directory()
                def call(op, **kw):
                    return invoke(dict(op=op, version=1, args=dict(output=str(root), asset=asset, **kw)))
                op = 'host.retire-plan.preview'
                with Host(root, asset, installed) as h:
                    p = h.portfolio
                    append = p.append
                    def interrupt(event):
                        append(event)
                        if event['kind'] == 'decision':
                            raise InterruptedError
                    p.append = interrupt
                    with self.assertRaises(InterruptedError):
                        h.tick(60, {'X': dict(price=price, volume=1, tradable=True)})
                    p.checkpoint()
                with Host(root, asset, installed) as h:
                    p = h.portfolio
                    before = call('host.status')['result']
                    a, b = before['pending']
                    args = dict(simulation_id=before['simulation_id'], decision_time=60, oids=[b, a])
                    for bad in (dict(simulation_id='other'), dict(decision_time=120), dict(oids=[a]),
                                dict(oids=[a, b, b]), dict(oids=[a, b, 'foreign']), dict(apply=True)):
                        self.assertIn('error', call(op, **(args | bad)))
                    self.assertTrue(call(op, **args)['result']['ready'])
                    self.assertEqual(call('host.status')['result'], before)
                    with self.assertRaises(InterruptedError):
                        p.restart(p.venue, 61, stop='accepted')
                    report = call(op, **args)['result']
                    self.assertFalse(report['ready'])
                    self.assertEqual(report['children'][a]['status'], 'UNKNOWN')
                    self.assertEqual(report['children'][b]['evidence'], 'CONFIRMED_UNSENT')
                    p.halt(62)
                    p.reconcile(63)
                    p.checkpoint()
                with Host(root, asset, installed) as h:
                    p = h.portfolio
                    report = call(op, **args)['result']
                    self.assertEqual(report['children'][a]['status'], 'LIVE')
                    self.assertEqual(report['children'][b]['evidence'], 'LOCALLY_RETIRED')
                    self.assertFalse(report['ready'])
                    p.clear_halt(64)
                    p.cancel(a, 65)
                    self.assertFalse(p.account.pending)
                    report = call(op, **args)['result']
                    self.assertFalse(report['ready'])
                    self.assertEqual(report['children'][a]['evidence'], 'NOT_PROVEN_UNSENT')
                    self.assertIn('error', call(op, **dict(args, oids=[b])))

    def test_callback_context(self):
        from decimal import Decimal, Inexact, ROUND_DOWN, getcontext, localcontext, setcontext

        def decide(asset, now, forecast, state, config):
            if config['instance'] == 'A':
                if replace:
                    setcontext(getcontext().copy())
                getcontext().prec = 5
                getcontext().rounding = ROUND_DOWN
                if fail:
                    raise RuntimeError('policy failed')
                return {}, state
            qty = 1 + int(Decimal(1) / 7 * 7 + Decimal('0.000001'))
            getcontext().traps[Inexact] = True
            return {'B': dict(symbol='X', quantity=qty, expires_at=now+60)}, state

        for asset, price, cash in [('stock', '100.01', '9799.88'), ('perp', '9999.9', '9999.99')]:
            for replace in (False, True):
                with self.subTest(asset=asset, replace=replace), localcontext(prec=19) as outer:
                    with Host(self.directory(), asset, {k: (1, decide) for k in 'AB'}) as h:
                        row = {'X': dict(price=price, volume=3, tradable=True)}
                        fail = True
                        with self.assertRaisesRegex(RuntimeError, 'policy failed'):
                            h.tick(60, row)
                        self.assertIs(getcontext(), outer)
                        self.assertFalse(h.portfolio.account.pending)
                        fail = False
                        self.assertTrue(h.tick(60, row))
                        order, = h.portfolio.account.pending.values()
                        self.assertEqual(order['owners'], {'B': 2})
                        self.assertTrue(h.tick(120, row))
                        self.assertEqual(h.portfolio.account.positions['X'], {'B': 2})
                        self.assertEqual(h.portfolio.account.cash, Decimal(cash))
                        self.assertIs(getcontext(), outer)
                        self.assertEqual(outer.prec, 19)

    def test_validator_context(self):
        from decimal import getcontext, localcontext
        from unittest.mock import patch
        from fl2.simulation import instances

        def validate(asset, current):
            getcontext().prec = 4
            raise ValueError('invalid forecast')

        def unavailable(owner, reason):
            self.assertEqual((owner, getcontext().prec), ('A', 28))
            getcontext().prec = 5

        def decide(asset, now, forecast, state, config):
            return {}, getcontext().prec

        decide.validate_forecast = validate
        run = instances({k: (1, decide) for k in 'AB'}, unavailable)
        configs = {'A': dict(version=1, requires_forecast=True), 'B': dict(version=1)}
        with localcontext(prec=19) as outer, patch('fl2.simulation.select', return_value=({}, None)):
            _, states = run('stock', 60, {}, {}, dict(instances=configs, market={}, account={}))
            self.assertEqual(states, {'B': dict(version=1, state=28)})
            self.assertEqual(outer.prec, 19)

    def test_direct_policy_context(self):
        from decimal import getcontext, localcontext, setcontext
        from fl2.simulation import Account, decision

        def decide(*args):
            setcontext(getcontext().copy())
            getcontext().prec = 4
            if fail:
                raise RuntimeError('policy failed')
            return {}, {}

        account = Account('stock')
        account.mark(100, 60)
        row = dict(time=60, price=100, volume=1, tradable=True)
        with localcontext(prec=19) as outer:
            fail = True
            with self.assertRaisesRegex(RuntimeError, 'policy failed'):
                decision(account, row, None, {}, decide)
            self.assertIs(getcontext(), outer)
            fail = False
            decision(account, row, None, {}, decide)
            self.assertIs(getcontext(), outer)

    def test_writer_default_context(self):
        script = '''
import decimal, sys
from pathlib import Path
decimal.DefaultContext.prec = 5
decimal.DefaultContext.rounding = decimal.ROUND_DOWN
decimal.DefaultContext.traps[decimal.Inexact] = True
decimal.DefaultContext.traps[decimal.InvalidOperation] = False
sys.path.insert(0, sys.argv[1])
from fl2.host import Host
from fl2.amounts import ledger_context
with ledger_context():
    assert decimal.getcontext().traps[decimal.InvalidOperation]
def decide(asset, now, forecast, state, config):
    return {'A': dict(symbol='X', quantity=1, expires_at=now+60)}, state
with Host(Path.cwd(), 'stock', {'A': (1, decide)}) as h:
    for now in (60, 120):
        assert h.tick(now, {'X': dict(price='100.01', volume=1, tradable=True)})
    assert h.portfolio.account.cash == decimal.Decimal('9899.94')
    h.portfolio.checkpoint()
assert decimal.DefaultContext.prec == 5
assert decimal.DefaultContext.traps[decimal.Inexact]
'''
        source = Path(sys.modules['fl2.host'].__file__).resolve().parents[1]
        subprocess.run([sys.executable, '-IB', '-c', script, str(source)], cwd=self.directory(), check=True, timeout=20)

    def test_writer_decimal_context(self):
        from decimal import Decimal, Inexact, ROUND_DOWN, localcontext
        from fl2.host import status

        def decide(asset, now, forecast, state, config):
            return {'A': dict(symbol='X', quantity=1, expires_at=now+60)}, state

        for asset, price in [('stock', '100.01'), ('perp', '9999.9')]:
            row = {'X': dict(price=price, volume=1, tradable=True)}
            installed = {'A': (1, decide)}
            with Host(self.directory(), asset, installed) as reference:
                reference.tick(60, row)
                pending = reference.portfolio.account.snapshot()
                reference.tick(120, row)
                filled = reference.portfolio.account.snapshot()
            for checkpoint in (False, True):
                root = self.directory()
                with self.subTest(asset=asset, checkpoint=checkpoint), localcontext(prec=5, rounding=ROUND_DOWN) as ctx:
                    ctx.traps[Inexact] = True
                    with Host(root, asset, installed) as h:
                        self.assertTrue(h.tick(60, row))
                        self.assertEqual(h.portfolio.account.snapshot(), pending)
                        self.assertTrue(h.tick(120, row))
                        self.assertEqual(h.portfolio.account.snapshot(), filled)
                        if checkpoint:
                            h.portfolio.checkpoint()
                    with Host(root, asset, installed) as h:
                        self.assertEqual(h.portfolio.account.available, Decimal(filled['available']))
                        self.assertEqual(h.portfolio.account.snapshot(), filled)
                        self.assertEqual(status(root, asset)['account'], filled)
                    self.assertEqual(ctx.prec, 5)
                    self.assertTrue(ctx.traps[Inexact])

    def test_status_unsettled(self):
        from decimal import Inexact, ROUND_DOWN, localcontext
        from fl2.host import retirement_preview, status

        def decide(asset, now, forecast, state, config):
            return {'A': dict(symbol='X', quantity=3 if now == 60 else 1, expires_at=now+60)}, state

        for asset, price in [('stock', 100), ('perp', 100000)]:
            with self.subTest(asset=asset):
                root = self.directory()
                with Host(root, asset, {'A': (1, decide)}) as h:
                    for now, amount in [(60, '0'), (120, '0'), (180, '100.01'), (240, '201.03'),
                                        (300, '101.02'), (360, '0')]:
                        mark = ('101.02' if now == 240 else '100.01') if asset == 'stock' else price
                        row = dict(price=mark, volume=1 if now >= 180 else 3, tradable=True)
                        if asset == 'stock' and now in (180, 240):
                            row['settle_at'] = now + 120
                        self.assertTrue(h.tick(now, {'X': row}))
                        if now == 240:
                            h.portfolio.checkpoint()
                        cut = status(root, asset)
                        self.assertEqual(cut['unsettled'], amount if asset == 'stock' else '0')
                        self.assertEqual(cut['account'], h.portfolio.account.snapshot())
                        args = root, asset, cut['simulation_id'], 60, ['X-60']
                        preview = retirement_preview(*args)
                        with localcontext(prec=4, rounding=ROUND_DOWN) as ctx:
                            ctx.traps[Inexact] = True
                            self.assertEqual(status(root, asset), cut)
                            self.assertEqual(retirement_preview(*args), preview)
                            self.assertEqual(ctx.prec, 4)
                            self.assertTrue(ctx.traps[Inexact])

    def test_status_waiting_terminal(self):
        from fl2.operations import invoke
        root = self.directory()
        request = dict(op='host.status', version=1, args=dict(output=str(root), asset='stock'))
        quotes = {s: dict(price=100, volume=2, tradable=True) for s in 'XY'}
        with Host(root, 'stock', INSTALLED) as h:
            p = h.portfolio
            p.minute(60, quotes, {s: {'A': 4} for s in quotes}, tif='DAY', end=180, send_before=90)
            v = p.venue
            v.trade(120, quotes)
            v.cancel('X-60', 180)
            v.cancel('Y-60', 179)
            reports = [json.loads(body) for body, in v.db.execute(
                'SELECT body FROM reports WHERE seq>? ORDER BY seq', (p.account.remote_cursor,))]
            fills = [e for e in reports if e['kind'] == 'fill']
            with v.db:
                v.db.execute('DELETE FROM reports WHERE seq>?', (p.account.remote_cursor,))
                for event in reports:
                    if event['kind'] == 'fill':
                        continue
                    if event.get('oid') == 'Y-60':
                        del event['reason'], event['ended_at']
                    v.report(**event)
            p.reconcile(190)
            cut = invoke(request)['result']
            x, y = (cut['pending'][s + '-60'] for s in 'XY')
            self.assertEqual((x['reason'], x['ended_at'], x['received_at']), ('expired', 180, 190))
            self.assertNotIn('reason', y)
            self.assertNotIn('ended_at', y)
            for row in (x, y):
                self.assertEqual((row['status'], row['missing_fills'], row['reserved']),
                                 ('AWAITING_FILLS', 2, '400.20'))
            self.assertEqual(invoke(request)['result'], cut)
            p.checkpoint()
            saved = json.loads(p.dump())
            self.assertEqual(saved['terminal_evidence_seq'], cut['seq'])
            self.assertEqual(saved['pending']['Y-60']['terminal_evidence'], {'received_at': 190})
            del saved['terminal_evidence_seq']
            for order in saved['pending'].values():
                del order['terminal_evidence']
            with p.db:
                p.db.execute('UPDATE checkpoint SET body=?', (json.dumps(saved),))
        self.assertEqual(invoke(request)['result'], cut)
        with Host(root, 'stock', INSTALLED) as h:
            p = h.portfolio
            p.checkpoint()
            upgraded = json.loads(p.dump())
            self.assertEqual(upgraded['pending']['X-60']['terminal_evidence']['reason'], 'expired')
            self.assertEqual(upgraded['pending']['Y-60']['terminal_evidence'], {'received_at': 190})
            upgraded['terminal_evidence_seq'] -= 1
            upgraded['pending']['Y-60']['terminal_evidence'] = {'reason': 'expired'}
            p.restore(upgraded)
            self.assertEqual(p.account.pending['Y-60']['terminal_evidence'], {'received_at': 190})
        with Host(root, 'stock', INSTALLED) as h:
            self.assertEqual(invoke(request)['result'], cut)
            p = h.portfolio
            for fill in fills:
                with p.venue.db:
                    p.venue.report(**fill)
                p.reconcile(200)
                del cut['pending'][fill['oid']]
                self.assertEqual(invoke(request)['result']['pending'], cut['pending'])
            self.assertEqual(p.account.reserved, 0)

    def test_status_order_terms(self):
        from fl2.operations import invoke
        for asset, price in [('stock', 100), ('perp', 100000)]:
            with self.subTest(asset=asset):
                root = self.directory()
                request = dict(op='host.status', version=1, args=dict(output=str(root), asset=asset))
                with Host(root, asset, INSTALLED) as h:
                    h.tick(60, {'X': dict(price=price, volume=5, tradable=True)})
                    p = h.portfolio
                    p.stop(121)
                    cut = invoke(request)['result']
                    order = cut['pending']['X-60']
                    self.assertEqual((order['send_before'], order['tif'], order['end']), (120, 'GTC', None))
                    self.assertEqual(order['status'], 'LIVE')
                    for key in ('end', 'send_before', 'tif'):
                        del p.account.pending['X-60'][key]
                        p.checkpoint()
                        del order[key]
                        self.assertEqual(invoke(request)['result'], cut)

    def test_status_while_writer_is_open(self):
        from fl2.operations import invoke
        for asset, price in [('stock', 100), ('perp', 100000)]:
            with self.subTest(asset=asset):
                root = self.directory()
                request = dict(op='host.status', version=1, args=dict(output=str(root), asset=asset))
                self.assertIn('error', invoke(request))
                self.assertFalse(list(root.iterdir()))
                row = {'X': dict(price=price, volume=5, tradable=True)}
                with Host(root, asset, INSTALLED) as h:
                    h.tick(60, row)
                    p = h.portfolio
                    p.checkpoint()
                    h.pause('A', 61)
                    p.venue.trade(120, row)
                    p.halt(120)
                    before = invoke(request)['result']
                    self.assertEqual(before['account'], p.account.snapshot())
                    self.assertEqual(before['control'], 'HALTED')
                    self.assertTrue(before['instances']['A']['paused'])
                    self.assertNotIn('state', before['instances']['B'])
                    self.assertEqual(before['pending']['X-60']['owners'], {'A': 3, 'B': 2})
                    self.assertLess(before['remote_cursor'], p.venue.report_tail)
                    self.assertEqual(invoke(request)['result'], before)
                    self.assertTrue(p.reconcile(120))
                    after = invoke(request)['result']
                    self.assertGreater(after['seq'], before['seq'])
                    self.assertEqual(after['account']['positions'], {'X': {'A': 3, 'B': 2}})
                    self.assertEqual(after['pending'], {})
                    self.assertEqual(after['decision_time'], 60)
                    self.assertEqual(after['control'], 'HALTED')
                self.assertEqual(invoke(request)['result'], after)

    def test_process_exit(self):
        root=self.directory()
        with Host(root,'stock',INSTALLED) as h:
            for now in (60,120,180):
                h.tick(now,ticks(5))
            expected=comparable(h.portfolio)
            baseline_id = expected[0].pop('simulation_id')
        for point in ('decision','fill'):
            with self.subTest(point=point):
                root=self.directory()
                result=subprocess.run([sys.executable,'-IB',str(Path(__file__).resolve()),'--crash',point],
                                      cwd=root,timeout=20)
                self.assertEqual(result.returncode,37)
                actual = self.finish(root)
                self.assertNotEqual(actual[0].pop('simulation_id'), baseline_id)
                self.assertEqual(actual, expected)

    def test_binding_clock(self):
        for asset in ('stock', 'perp'):
            for mode in ('in_place', 'journal', 'checkpoint'):
                with self.subTest(asset=asset, mode=mode):
                    self.binding_clock(asset, mode)

    def binding_clock(self, asset, mode):
        calls = []
        def observe(asset, now, forecast, state, config):
            calls.append((now,config['instance'],config['version']))
            return {}, state
        root = self.directory()
        quote = ticks(1)
        if asset == 'perp':
            quote['X']['price'] = 100000
        owned = {'A':(1,observe), 'B':(1,observe)}
        host = Host(root,asset,owned)
        self.addCleanup(host.close)
        self.assertTrue(host.tick(60,quote))
        host.switch('A',2,observe,240,state={})
        owned['A'] = (2,observe)
        if mode != 'in_place':
            if mode == 'checkpoint':
                host.portfolio.checkpoint()
            host.close()
            host = Host(root,asset,owned)
            self.addCleanup(host.close)
        self.assertFalse(host.tick(120,quote))
        self.assertEqual(host.portfolio.account.decision_time,60)
        self.assertEqual(host.portfolio.venue.time,60)
        self.assertEqual(calls,[(60,'A',1),(60,'B',1)])
        with self.assertRaises(ValueError):
            host.switch('B',2,observe,239,state={})
        self.assertTrue(host.tick(240,quote))
        self.assertEqual(calls[-2:],[(240,'A',2),(240,'B',1)])
        host.switch('B',2,observe,240,state={})
        self.assertFalse(host.tick(240,quote))
        host.switch('A',3,observe,360,state={})
        self.assertFalse(host.tick(300,quote))
        self.assertEqual(host.portfolio.account.decision_time,240)
        self.assertTrue(host.tick(360,quote))
        self.assertEqual(calls[4:],[(360,'A',3),(360,'B',2)])

    def test_unconfirmed_switch(self):
        root = self.directory()
        with Host(root,'stock',INSTALLED) as h:
            p = h.portfolio
            send = p.venue.send
            def lost(*args):
                send(*args)
                raise ConnectionError('reply lost')
            p.venue.send = lost
            with self.assertRaises(ConnectionError):
                h.tick(60,ticks(5))
            self.assertEqual(p.account.pending['X-60']['status'],'UNKNOWN')
        with Host(root,'stock',INSTALLED) as h:
            p = h.portfolio
            p.venue.online = False
            with self.assertRaisesRegex(ValueError,'reconciliation'):
                h.switch('A',2,strategy,60,state={})
            p.venue.online = True
            with self.assertRaisesRegex(ValueError,'pending'):
                h.switch('A',2,strategy,60,state={})
            self.assertEqual(p.account.pending['X-60']['status'],'LIVE')
            self.assertEqual(p.account.state['A']['version'],1)
            self.assertEqual(p.account.count,1)

    def test_switch(self):
        root=self.directory()
        def upgraded(asset, now, forecast, state, config):
            return {}, dict(counter=state['counter']+1)
        updated={'A':(2,upgraded),'B':INSTALLED['B']}
        with Host(root,'stock',INSTALLED) as h:
            h.tick(60,ticks(5))
            with self.assertRaisesRegex(ValueError,'pending'):
                h.switch('A',2,upgraded,60,state={'counter':7})
            h.portfolio.venue.online=False
            self.assertFalse(h.tick(120,ticks(5)))
            with self.assertRaisesRegex(ValueError,'reconciliation'):
                h.switch('A',2,upgraded,120,state={'counter':7})
            h.portfolio.venue.online=True
            h.tick(120,ticks(5))
            h.portfolio.checkpoint()
            h.switch('A',2,upgraded,120,state={'counter':7})
        with self.assertRaisesRegex(ValueError,'bindings'):
            Host(root,'stock',INSTALLED)
        with Host(root,'stock',updated) as h:
            a=h.portfolio.account
            self.assertEqual(a.state['B'],dict(version=1,state={'slots':[60,120]}))
            self.assertEqual(a.positions,{'X':{'A':3,'B':2}})
            self.assertFalse(h.tick(120,ticks(5)))
            h.tick(180,ticks(5))
            self.assertEqual(a.state['A'],dict(version=2,state={'counter':8}))
            self.assertEqual(a.state['B']['state']['slots'],[60,120,180])
            self.assertEqual(a.count,1)


if __name__=='__main__':
    if sys.argv[1:2]==['--crash']:
        crash(sys.argv[2])
    else:
        unittest.main()
