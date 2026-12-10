"""Original recovery chronology has independently calculated economic effects."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

import pytest

from factorlab.integrations.alpaca.portfolio import AlpacaPortfolioRunner
from factorlab.trading.contracts import OrderEvent, OrderIntent, OrderSnapshot, OrderStatus as S, OrderType, Side
from factorlab.trading.ledger_reducers import reduce_portfolio_event
from factorlab.trading.portfolio_execution import PortfolioStore
from factorlab.trading.state import OrderRecord
from factorlab.trading.storage import dumps
from test_alpaca_portfolio import Adapter, Missing, NOW, create


class Writer:
    def __init__(self, store):
        self.store = store
    def resume(self):
        pass
    def submit(self, event, *, committed_at):
        with self.store.transaction():
            reduce_portfolio_event(self.store.db, event)


def _recover_in_new_process(path, plan, events, split, writer_backed):
    adapter = Adapter()
    adapter.positions['AAPL'] = D(3) if split else D(1)
    adapter.cash = D(90)
    adapter.store.activity_changes = lambda checkpoint: (dict(rowid=2, id='frontier'), iter(()))
    store = PortfolioStore(path)
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    runner.bridge.query_order = events.__getitem__
    if writer_backed:
        runner.executor.reconcile('paper', event_writer=Writer(store))
    else:
        with store.transaction():
            runner.executor._recover_account('paper')
    average = D(10) if split else D(20)
    for full_history in (False, True):
        report = runner.report(plan, full_history=full_history)
        assert report.realized_pnl == D(20) - average
        assert report.positions[0].owned_quantity == (D(3) if split else D(1))
        assert report.positions[0].owned_cost_basis == (D(30) if split else D(20))
    store.close()


@pytest.mark.parametrize('writer_backed', [False, True])
@pytest.mark.parametrize('separate_plans', [False, True])
@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize('partial', [False, True])
@pytest.mark.parametrize('split', [False, True])
def test_candidates_preserve_original_economic_order(tmp_path, monkeypatch, writer_backed, separate_plans, reverse, partial, split):
    path = tmp_path / 'portfolio.sqlite'
    store = PortfolioStore(path)
    adapter = Adapter()
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    first = create(runner)
    store.db.execute("UPDATE portfolio_claims SET quantity='1',initial_quantity='1',entry_price='10'")
    store.record_metadata('portfolio-initial-capital:paper', D(100))
    later = first
    if separate_plans:
        plan = store.plan(first)
        plan['id'] = 'later-plan'
        plan['request']['session'] = 'later'
        store.db.execute('INSERT INTO portfolio_plans VALUES (?,?,?,?,?)',
                         (plan['id'], 'paper', 'ALP-E03 TEST', 'later', dumps(plan)))
        later = plan['id']
    # Across plans insertion chronology takes precedence over lexical client ID.
    buy, sell = ('z-buy', 'a-sell') if separate_plans else ('a-buy', 'z-sell')
    observed = []
    events = {}
    for key, side, price, identity, status in ((buy, Side.BUY, D(30), first, S.CANCELED),
                                              (sell, Side.SELL, D(20), later, S.SUBMITTED)):
        intent = OrderIntent(adapter.read_account().market, 'AAPL', side, OrderType.LIMIT, D(2) if partial else D(1), price, key)
        record = OrderRecord(OrderSnapshot(intent, status=status, exchange_order_id='exchange-' + key), NOW, price, status)
        order = dict(record=record, reference_price=price, reservation_price=price, attempted=True,
                     uncertain=False, filled_notional=D(0))
        store.db.execute('INSERT INTO portfolio_orders VALUES (?,?,?,?)', (key, identity, dumps(order), int(status != S.CANCELED)))
        events[key] = OrderEvent(key, 'exchange-' + key, (S.CANCELED if key == buy else S.PARTIALLY_FILLED) if partial else S.FILLED,
                                D(1), price, NOW + timedelta(hours=2 if key == sell else 0),
                                'synthetic', 'fill-' + key, cumulative_filled_notional=price)
    changed = [sell, buy, buy] if reverse else [buy, sell, buy]
    adapter.store.activity_changes = lambda checkpoint: (dict(rowid=2, id='frontier'), iter(changed) if checkpoint is None else iter(()))
    def query(key):
        observed.append(key)
        return events[key]
    monkeypatch.setattr(runner.bridge, 'query_order', query)
    adapter.positions['AAPL'], adapter.cash = D(1), D(90)
    if split:
        action = dict(id='interleaved-split', symbol='AAPL', quantity_ratio=D(2), basis_ratio=D(1),
                      cash_flow=D(0), effective_at=NOW + timedelta(hours=1))
        store.db.execute('INSERT INTO portfolio_corporate_actions VALUES (?,?,?,?)',
                         ('paper', 'ALP-E03 TEST', action['id'], dumps(action)))
    statements = []
    store.db.set_trace_callback(statements.append)
    with store.transaction():
        originals, _ = runner.bridge.recovery_candidates('paper', refresh=False)
        assert list(originals) == [(first, buy), (later, sell)]
    store.db.set_trace_callback(None)
    lookups = [sql for sql in statements if sql.startswith('SELECT p.rowid,o.plan')]
    assert len(lookups) == 2
    query_plan = store.db.execute(
        'EXPLAIN QUERY PLAN SELECT p.rowid,o.plan FROM portfolio_orders o '
        'JOIN portfolio_plans p ON p.id=o.plan WHERE o.id=? AND p.account=?', (buy, 'paper')).fetchall()
    assert all('SEARCH' in row[3] for row in query_plan)
    def recover():
        if writer_backed:
            runner.executor.reconcile('paper', event_writer=Writer(store))
        else:
            with store.transaction():
                runner.executor._recover_account('paper')
    # Roll back local economics and its inspection checkpoint at an actual write boundary.
    if not writer_backed:
        commit = runner.bridge.commit_recovery
        def fail(checkpoint):
            commit(checkpoint)
            raise KeyboardInterrupt('before commit')
        monkeypatch.setattr(runner.bridge, 'commit_recovery', fail)
        with pytest.raises(KeyboardInterrupt):
            recover()
        assert store.portfolio_order(buy)['filled_notional'] == 0
        monkeypatch.setattr(runner.bridge, 'commit_recovery', commit)
    observed.clear()
    recover()
    assert observed[:2] == [buy, sell]
    # Independent reference: pool cost40 over2 shares, or4 after the split.
    average = D(40) / (4 if split else 2)
    remaining = D(3) if split else D(1)
    if split:
        store.db.execute("UPDATE portfolio_claims SET quantity='3'")
        adapter.positions['AAPL'] = D(3)
    for compact in (False, True):
        report = runner.executor.report(later, official_equity=D(100), readonly=not compact,
                                       account=adapter.read_account(), compact=compact)
        assert report.realized_pnl == D(20) - average
        assert report.positions[0].owned_quantity == remaining
        assert report.positions[0].owned_cost_basis == average * remaining
    recover()
    store.close()
    store = PortfolioStore(path)
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    monkeypatch.setattr(runner.bridge, 'query_order', query)
    recover()
    compact = runner.report(later)
    full = runner.report(later, full_history=True)
    assert compact == replace(full, fills=())
    assert compact.realized_pnl == D(20) - average
    assert compact.positions[0].owned_cost_basis == average * remaining
    store.close()
    from multiprocessing import get_context
    process = get_context('spawn').Process(
        target=_recover_in_new_process, args=(path, later, events, split, writer_backed))
    process.start()
    try:
        process.join(30)
        assert not process.is_alive(), 'recovery process did not finish'
        assert process.exitcode == 0
    finally:
        if process.is_alive():
            process.kill()
            process.join(30)
