from pathlib import Path
from decimal import Decimal as D
from unittest import TestCase
import json, tempfile, sys
import os, subprocess

if __name__ == '__main__':
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent / 'tools')]

from test_synthetic_orders import Host, setup


def audit_unresolved(p, scope, payment, revisions, booked):
    from funding_audit import inspect_portfolio
    from funding_snapshot import funding_snapshot
    from funding_window import capture

    before = p.db.total_changes, p.venue.db.total_changes, p.account.cash, p.account.flows.copy()
    direct = inspect_portfolio(p)
    with funding_snapshot(p) as read:
        assert read() == direct
    detail, = direct['details']
    assert detail['unresolved'] == len(revisions)
    assert detail['raw'] == detail['receipts'] == detail['postings'] == int(booked)
    assert direct['matched'] == booked
    if not booked:
        assert direct['differences'][0]['kind'] == 'no_independent_notice'
    result = capture(p)(scope['account'], 'X', [], [], start_ms=payment['time'], end_ms=payment['time'],
                        local_time_unit='s', trade_time_unit='ms', venue=scope['venue'],
                        environment=scope['environment'])
    rows = result['external_journal']
    assert [row['partial_ranks'] for row in rows if row['kind'] == 'unresolved'] == revisions
    assert len(result['local_cut']['notice_seqs']) == int(booked)
    assert not result['interval_matched']
    assert before == (p.db.total_changes, p.venue.db.total_changes, p.account.cash, p.account.flows)


def run(root, mode, phase):
    double = mode in ('double', 'zero', 'rounded')
    rows = []
    fs = {}
    accepted = {}
    live = {}
    pay = []
    calls = []
    cash = '10000'
    pos = 0
    ranks = {}
    reverse = mode != 'forward'
    first = 'X-60'

    def strategy(k):
        def callback(m, t, *args):
            calls.append((k, t))
            return {
                k: dict(
                    symbol='X',
                    quantity=2 if k == 'A' else (2 if double else 1) * int(t != 120),
                    expires_at=t + 600,
                )
            }, {}

        return callback

    def send(req):
        oid = req['oid']
        assert oid not in accepted
        rem = len(accepted) + 17
        accepted[oid] = dict(symbol='X', remote=rem)
        live[oid] = dict(
            accepted[oid], filled=0, **{k: req[k] for k in ('qty', 'reduce_only', 'tif', 'limit')}
        )
        fs[oid] = []
        w.accepted.add(oid)
        return dict(w.scope, **accepted[oid], oid=oid, kind='accept', accepted_at=int(oid[2:]))

    def fill(t, fid, q, at):
        oid = f'X-{t}'
        o = live[oid]
        o['qty'] -= q
        o['filled'] += abs(q)
        if not o['qty']:
            del live[oid]
        f = dict(
            w.scope,
            **accepted[oid],
            kind='fill',
            fid=fid,
            oid=oid,
            allocation_seq=len(fs[oid]) + 1,
            qty=q,
            executed_at=at,
            settle_at=None,
            price='100000',
            fee='.05',
        )
        fs[oid].append(f)
        return f

    def snapshot(c):
        values = [f for group in fs.values() for f in group]
        values = values[::-1] if reverse else values
        return dict(
            w.opening_snapshot(c),
            through=len(rows),
            open_orders=live,
            acceptances=accepted,
            positions={'X': pos} if pos else {},
            cash=cash,
            funding_income=pay[::-1],
            executions={
                f['fid']: {
                    k: f[k]
                    for k in (
                        'oid',
                        'symbol',
                        'remote',
                        'qty',
                        'price',
                        'fee',
                        'allocation_seq',
                        'executed_at',
                        'settle_at',
                    )
                }
                for f in values
            },
        )

    def payment(at, n):
        return dict(
            w.scope,
            symbol='X',
            id=f'p{at}',
            time=at * 1000,
            asset='USDT',
            mark='100000',
            rate='.001',
            position=n,
            amount=str(-D('.10') * n),
            exchange_rank=2,
        )

    _, ticks, w, ad, _ = setup(root, 'perp', 'ok')
    w.account_snapshot = snapshot
    w.send = send
    w.reports = lambda after: [dict(row, delivery=i) for i, row in enumerate(rows[after:], after + 1)]
    w.query_fills = lambda req: [
        dict(req, page=1, pages=1, complete=True, authoritative=True, fills=fs[req['oid']])
    ]
    w.query_funding = lambda req: dict(
        req, complete=True, authoritative=True, account_lifetime=True, payments=pay, fill_ranks=ranks
    )

    def restore(t, q):
        oid = f'X-{t}'
        accepted[oid] = dict(symbol='X', remote=17 + len(accepted))
        w.accepted.add(oid)
        fs[oid] = []
        live[oid] = dict(accepted[oid], qty=q, filled=0, limit='100000.0', tif='GTC', reduce_only=q < 0)

    with Host(root, 'perp', {k: (1, strategy(k)) for k in 'AB'}, adapter=ad) as h:
        p = h.portfolio
        a = p.account
        if phase == 'seed':
            assert h.tick(60, ticks)
            h.pause('A', 61)
        else:
            restore(60, 4 if double else 3)
        rows.extend([fill(60, fid, 1, 61) for fid in ('9001', '7', '512')])
        pos = 3
        cash = '9999.85'
        if double:
            rows.append(fill(60, '888', 1, 61))
            pos = 4
            cash = '9999.80'
        if mode == 'swap':
            pay.append(payment(61, 1))
            ranks.update({'9001': 1, '7': 3, '512': 4})
            cash = '9999.75'
            if phase == 'late':
                ranks.update({'9001': 4, '512': 1})
                assert not p.resume(131)
                ranks.update({'9001': 1, '512': 4})
            assert not h.tick({'seed': 120, 'late': 180, 'audit': 240}[phase], ticks)
            assert a.cash == D('9999.85') and not a.funding and list(accepted) == ['X-60']
            assert [json.loads(b)['partial_ranks'] for b, in p.db.execute(
                "select body from events where json_extract(body,'$.partial_ranks') is not null"
            )] == [ranks]
            audit_unresolved(p, w.scope, pay[0], [ranks], False)
            if phase != 'audit':
                os._exit(71 if phase == 'seed' else 72)
            return
        if phase == 'seed':
            assert h.tick(120, ticks)
        else:
            restore(120, -2 if double else -1)
        fee = payment(130, pos)
        if mode == 'zero':
            fee.update(rate='0', amount='0')
        if mode == 'rounded':
            fee.update(rate='.00000000002', amount='-.00000001')
        pay.append(fee)
        cash = str(D(cash) + D(fee['amount']))
        rows.append(dict(fee, kind='funding'))
        if phase == 'seed':
            assert p.resume(130)
            os._exit(71)
        if double:
            for i in (1, 2):
                fid = 's' + str(i)
                rows.append(fill(120, fid, -1, 130))
                pos -= 1
                cash = str(D(cash) - D('.05'))
                if phase == str(i):
                    assert not p.resume(131 + i)
                    ranks[fid] = 2 + i
                    assert not p.resume(131 + i)
                    ranks[fid] = 1
                    assert not p.resume(131 + i)
                    ranks[fid] = 2 + i
                    assert not p.resume(131 + i) and a.cash == D(cash)
                    p.checkpoint()
                    os._exit(72)
                ranks[fid] = 2 + i
            p.db.execute('PRAGMA reverse_unordered_selects=ON')
            for fid in ('s1', 's2'):
                saved = ranks.pop(fid)
                assert not p.resume(140)
                ranks[fid] = 7
                assert not p.resume(141)
                ranks[fid] = saved
            assert not p.resume(142) and a.cash == D(cash)
            history = [
                json.loads(b)
                for b, in p.db.execute(
                    "select body from events where json_extract(body,'$.fill_ranks') is not null "
                    "or json_extract(body,'$.partial_ranks') is not null order by seq"
                )
            ]
            booked, *notices = history
            assert booked['kind'] == 'funding' and booked['fill_ranks'] == {}
            assert booked['positions'] == {'A': '2', 'B': '2'}
            assert a.funding == -D(fee['amount'])
            assert all(e['kind'] == 'funding_notice' and 'allocations' not in e for e in notices)
            assert [e['partial_ranks'] for e in notices] == [{'s1': 3}, {'s1': 3, 's2': 4}]
            audit_unresolved(p, w.scope, fee, [{'s1': 3}, {'s1': 3, 's2': 4}], True)
            assert not h.tick(180, ticks) and list(accepted) == ['X-60', 'X-120']
            return
        stamp = {'same': 130, 'earlier': 129, 'before': 130}.get(mode, 131)
        f = fill(120, '3', -1, stamp)
        pos = 2
        cash = str(D(cash) - D('.05'))
        if stamp == 130:
            ranks['3'] = 1 if mode == 'before' else 3
        if mode == 'income_first':
            pay.append(payment(140, 2))
            cash = str(D(cash) - D('.20'))
            rows.append(dict(pay[-1], kind='funding'))
        rows.append(
            dict(
                w.scope,
                **accepted['X-120'],
                oid='X-120',
                kind='terminal',
                authoritative=True,
                final_cumulative=True,
                ended_at=141,
                reason='filled',
                cumulative=1,
            )
        )
        if phase == 'late':
            assert p.reconcile(142)
            assert not p.resume(143)
            assert p.recover_fills('X-120', 144) == 'recovered'
            assert p.resume(145) == (mode not in ('same', 'before', 'earlier'))
            os._exit(72)
        rows.append(f)
        if mode != 'income_first':
            pay.append(payment(140, 2))
            cash = str(D(cash) - D('.20'))
        if mode == 'before':
            assert not p.resume(146)
            ranks['3'] = 3
        ok = stamp > 130
        assert p.resume(147) == ok
        assert h.tick(180, ticks) == ok and not h.tick(180, ticks)
        assert list(accepted) == ['X-60', 'X-120'] + (['X-180'] if ok else [])
        if ok:
            assert a.cash == D(cash)
        assert a.funding == D('.30' if not ok else '.50')


class IncomeExtension(TestCase):
    def test_equal_amount_changed_inventory(self):
        from funding_attribution import attribute
        from synthetic_income import _extends

        def settle(a, b, amount):
            fills = [
                dict(account='acct', symbol='X', time=1, id=k, qty=q, owner=k)
                for k, q in [('A', a), ('B', b)]
            ]
            payment = dict(
                account='acct', symbol='X', time=2, id='p', amount=amount, asset='USDT', position=4
            )
            r = attribute('acct', 'X', {}, fills, [payment], verify_position=True)
            return dict(fill_ranks={}, positions=r['positions']['p'], allocations=r['allocations']['p'])

        for amount in ('0', '-0.00000001'):
            prior = settle(2, 2, amount)
            revised = settle(3, 1, amount)
            assert prior['allocations'] == revised['allocations']
            assert not _extends(prior, {'new': 3}, revised['positions'], revised['allocations'])

    def test_reopen(self):
        for mode in (
            'after',
            'same',
            'before',
            'earlier',
            'swap',
            'income_first',
            'double',
            'zero',
            'rounded',
        ):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                for phase in (
                    ['seed', '1', '2'] if mode in ('double', 'zero', 'rounded') else ['seed', 'late']
                ):
                    assert subprocess.run(
                        [sys.executable, '-BP', __file__, tmp, mode, phase]
                    ).returncode == (71 if phase == 'seed' else 72)
                run(Path(tmp), mode, 'audit')


if __name__ == '__main__':
    run(Path(sys.argv[1]), *sys.argv[2:])
