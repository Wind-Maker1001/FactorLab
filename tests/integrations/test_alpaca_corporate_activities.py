"""Official nontrade receipts stay separate from execution-fill ingestion."""
from types import SimpleNamespace
from datetime import datetime, timezone
from decimal import Decimal as D

from factorlab.trading.contracts import AccountSnapshot, AssetBalance, Market, Position
from factorlab.trading.portfolio_execution import PortfolioExecutor

import pytest

from factorlab.integrations.alpaca.adapter import AlpacaAdapter
from factorlab.integrations.alpaca.corporate_actions import CorporateReceiptJournal
from factorlab.trading.portfolio_execution import PortfolioStore


@pytest.mark.parametrize('missing', ['old_rate', 'new_rate', 'ex_date'])
def test_missing_split_terms_block_without_posting(tmp_path, missing):
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    store.db.execute('INSERT INTO portfolio_claims VALUES (?,?,?,?,?,?)',
                     ('paper', 'AAPL', 'alpha', '10', '10', '100'))
    terms = dict(id='split', ca_type='split', initiating_symbol='AAPL',
                 ex_date='2026-11-24', old_rate='1', new_rate='2')
    del terms[missing]
    receipt = dict(id='split', activity_type='SSP', symbol='AAPL',
                   date='2026-11-24', net_amount='0', qty='10')
    blocked = CorporateReceiptJournal(store, 'paper').reconcile_account(
        PortfolioExecutor(None, store), announcements=[terms], receipts=[receipt])
    assert blocked == {'AAPL': ('AMBIGUOUS_OFFICIAL_SPLIT_TERMS' if missing == 'ex_date'
                               else 'INVALID_OFFICIAL_SPLIT_TERMS')}
    assert store.db.execute('SELECT COUNT(*) FROM portfolio_corporate_actions').fetchone()[0] == 0
    store.close()


def test_nontrade_activity_pagination_preserves_filters_and_dividend_eligibility():
    calls = []
    first = [dict(id=str(i), activity_type='SSP', symbol='AAPL') for i in range(100)]
    dividend = dict(id='dividend', activity_type='DIV', symbol='AAPL',
                    qty='10', net_amount='2.50', per_share_amount='.25', date='2026-11-24')

    def request(method, path, *, params):
        calls.append((method, path, dict(params)))
        assert 'activity_types' not in params
        return first if 'page_token' not in params else [
            dict(id='fill', activity_type='FILL'), dividend,
            dict(id='cash', activity_type='CSD')]

    adapter = object.__new__(AlpacaAdapter)
    adapter.http = SimpleNamespace(request=request)
    result = adapter.read_corporate_activities(after='2026-11-23T00:00:00Z')
    assert len(result) == 101
    assert result[-1] == dividend
    assert calls[0][1] == calls[1][1] == '/v2/account/activities'
    assert calls[1][2]['page_token'] == '99'
    for _, _, params in calls:
        assert params['after'] == '2026-11-23T00:00:00Z'
        assert 'activity_types' not in params
        assert params['direction'] == 'asc'


def test_official_split_batch_and_dividend_post_without_changing_dividend_shares(tmp_path):
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    for symbol in ('AAPL', 'QQQ', 'GE'):
        store.db.execute('INSERT INTO portfolio_claims VALUES (?,?,?,?,?,?)',
                         ('paper', symbol, 'v69', '10', '10', '100'))
    account = AccountSnapshot(Market.ALPACA_US_EQUITY, 'paper',
        (AssetBalance('USD', D(100), D(0)),),
        tuple(Position(symbol, quantity, D(100), D(100), 'USD')
              for symbol, quantity in [('AAPL', D(40)), ('QQQ', D(10)), ('GE', D(10))]),
        (), datetime(2026, 11, 24, tzinfo=timezone.utc), True)
    executor = PortfolioExecutor(SimpleNamespace(read_account=lambda: account), store)
    journal = CorporateReceiptJournal(store, 'paper')
    announcements = [dict(id=f'ann-{day}', ca_type='split', initiating_symbol='AAPL',
                          ex_date=day, old_rate='1', new_rate='2')
                     for day in ('2026-11-23', '2026-11-24')]
    announcements.append(dict(id='div-ann', ca_type='dividend', ca_sub_type='cash', initiating_symbol='QQQ',
                              ex_date='2026-11-23', payable_date='2026-11-24'))
    receipts = [dict(id=f'ssp-{day}', activity_type='SSP', symbol='AAPL',
                     date=day, net_amount='0', qty='10')
                for day in ('2026-11-23', '2026-11-24')]
    receipts += [dict(id='div', activity_type='DIV', symbol='QQQ',
                      date='2026-11-24', net_amount='2.5', qty='10'),
                 dict(id='spin', activity_type='SSO', symbol='GE',
                      date='2026-11-24', net_amount='0', qty='1')]
    for _ in range(2):
        blocked = journal.reconcile(executor, strategy_id='v69',
                                    announcements=announcements, receipts=receipts)
        assert blocked == {'GE': 'OFFICIAL_CORPORATE_ALLOCATION_REQUIRED'}
    claims = dict(store.db.execute('SELECT symbol,quantity FROM portfolio_claims'))
    assert D(claims['AAPL']) == 40
    assert D(claims['QQQ']) == 10
    actions = store.db.execute('SELECT payload FROM portfolio_corporate_actions').fetchall()
    assert len(actions) == 3
    assert journal.read('spin') == receipts[-1]
    store.close()


def test_account_receipt_is_apportioned_once_across_shared_owners(tmp_path):
    path = tmp_path / 'portfolio.sqlite3'
    store = PortfolioStore(path)
    for owner, quantity in [('alpha', '3'), ('beta', '7'), ('flat', '0')]:
        store.db.execute('INSERT INTO portfolio_claims VALUES (?,?,?,?,?,?)',
                         ('paper', 'AAPL', owner, quantity, quantity, '100'))
    account = AccountSnapshot(Market.ALPACA_US_EQUITY, 'paper',
        (AssetBalance('USD', D(100), D(0)),),
        (Position('AAPL', D(20), D(50), D(50), 'USD'),),
        (), datetime(2026, 11, 24, tzinfo=timezone.utc), True)
    broker = SimpleNamespace(read_account=lambda: account)
    announcements = [dict(id='split', ca_type='split', initiating_symbol='AAPL',
                          ex_date='2026-11-24', old_rate='1', new_rate='2'),
                     dict(id='div-ann', ca_type='dividend', ca_sub_type='cash', initiating_symbol='AAPL',
                          ex_date='2026-11-20', record_date='2026-11-20',
                          payable_date='2026-11-23')]
    receipts = [dict(id='div', activity_type='DIV', symbol='AAPL',
                     date='2026-11-23', net_amount='1.01', qty='10'),
                dict(id='split', activity_type='SSP', symbol='AAPL',
                     date='2026-11-24', net_amount='0', qty='10')]
    journal = CorporateReceiptJournal(store, 'paper')
    assert journal.reconcile_account(PortfolioExecutor(broker, store),
        announcements=announcements, receipts=receipts) == {}
    assert store.holdings('paper', 'alpha')['AAPL'] == 6
    assert store.holdings('paper', 'beta')['AAPL'] == 14
    from factorlab.trading.storage import decode
    import json
    posted = {(owner, event): decode(json.loads(payload))
              for owner, event, payload in store.db.execute(
                  'SELECT strategy,event,payload FROM portfolio_corporate_actions')}
    assert posted['alpha', 'alpaca-nta:div']['cash_flow'] == D('.303')
    assert posted['beta', 'alpaca-nta:div']['cash_flow'] == D('.707')
    store.close()
    store = PortfolioStore(path)
    assert CorporateReceiptJournal(store, 'paper').reconcile_account(
        PortfolioExecutor(broker, store), announcements=announcements, receipts=receipts) == {}
    assert store.db.execute('SELECT COUNT(*) FROM portfolio_corporate_actions').fetchone()[0] == 4
    store.close()


def test_late_dividend_for_flat_inventory_still_requires_historical_entitlement(tmp_path):
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    store.db.execute('INSERT INTO portfolio_claims VALUES (?,?,?,?,?,?)',
                     ('paper', 'AAPL', 'alpha', '0', '0', '100'))
    receipt = dict(id='late-div', activity_type='DIV', symbol='AAPL',
                   date='2026-11-23', net_amount='1', qty='10')
    blocked = CorporateReceiptJournal(store, 'paper').reconcile_account(
        PortfolioExecutor(None, store), announcements=[], receipts=[receipt])
    assert blocked == {'AAPL': 'DIVIDEND_ENTITLEMENT_OWNERSHIP_REQUIRED'}
    assert store.db.execute('SELECT COUNT(*) FROM portfolio_corporate_actions').fetchone()[0] == 0
    store.close()


def test_partially_posted_legacy_receipt_cannot_be_reallocated_in_full(tmp_path):
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    for owner, quantity in [('alpha', '3'), ('beta', '7')]:
        store.db.execute('INSERT INTO portfolio_claims VALUES (?,?,?,?,?,?)',
                         ('paper', 'AAPL', owner, quantity, quantity, '100'))
    account = AccountSnapshot(Market.ALPACA_US_EQUITY, 'paper',
        (AssetBalance('USD', D(100), D(0)),),
        (Position('AAPL', D(10), D(100), D(100), 'USD'),),
        (), datetime(2026, 11, 24, tzinfo=timezone.utc), True)
    executor = PortfolioExecutor(SimpleNamespace(read_account=lambda: account), store)
    receipt = dict(id='legacy-div', activity_type='DIV', symbol='AAPL',
                   date='2026-11-23', net_amount='1', qty='10')
    executor.record_corporate_actions(account_id='paper', strategy_id='alpha', actions=[
        dict(id='alpaca-nta:legacy-div', symbol='AAPL', quantity_ratio=D(1),
             basis_ratio=D(1), cash_flow=D('.3'), evidence={'receipt': receipt})])
    blocked = CorporateReceiptJournal(store, 'paper').reconcile_account(executor,
        announcements=[], receipts=[receipt])
    assert blocked == {'AAPL': 'PARTIALLY_POSTED_ACCOUNT_CORPORATE_RECEIPT'}
    assert store.db.execute('SELECT COUNT(*) FROM portfolio_corporate_actions').fetchone()[0] == 1
    store.close()


@pytest.mark.parametrize('kind', ['DIV', 'DIVNRA', 'DIVFEE'])
@pytest.mark.parametrize('sides', [('buy',), ('sell',), ('sell', 'buy')])
def test_dividend_ex_to_payment_orders_block_current_owner_allocation(tmp_path, kind, sides):
    import json
    from factorlab.trading.contracts import OrderIntent, OrderSnapshot, OrderType, Side
    from factorlab.trading.state import OrderRecord
    from factorlab.trading.storage import encode

    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    for owner, quantity in [('alpha', '0'), ('beta', '10')]:
        store.db.execute('INSERT INTO portfolio_claims VALUES (?,?,?,?,?,?)',
                         ('paper', 'AAPL', owner, quantity, quantity, '100'))
    for index, side in enumerate(sides):
        identity = str(index)
        store.db.execute('INSERT INTO portfolio_plans VALUES (?,?,?,?,?)',
                         (identity, 'paper', 'alpha' if index == 0 else 'beta', 'session', '{}'))
        intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side[side.upper()],
                             OrderType.MARKET, D(10), None, identity)
        record = OrderRecord(OrderSnapshot(intent),
                             datetime(2026, 11, 23, 15, tzinfo=timezone.utc), D(100))
        store.db.execute('INSERT INTO portfolio_orders VALUES (?,?,?,?)',
                         (identity, identity, json.dumps(encode({'record': record})), 0))
    receipt = dict(id='div', activity_type=kind, symbol='AAPL',
                   date='2026-11-24', net_amount='1.01', qty='10')
    announcements = [dict(id='ann', ca_type='dividend', ca_sub_type='cash', initiating_symbol='AAPL',
                          ex_date='2026-11-20', record_date='2026-11-20',
                          payable_date='2026-11-24')]
    blocked = CorporateReceiptJournal(store, 'paper').reconcile_account(
        PortfolioExecutor(None, store), announcements=announcements, receipts=[receipt])
    assert blocked == {'AAPL': 'CORPORATE_ACTION_EXECUTION_CHRONOLOGY_REQUIRED'}
    assert store.db.execute('SELECT COUNT(*) FROM portfolio_corporate_actions').fetchone()[0] == 0
    store.close()


@pytest.mark.parametrize('association', ['missing', 'missing_ex', 'wrong_payment', 'ambiguous',
                                         'stock', 'missing_subtype'])
def test_dividend_requires_unique_payment_association(tmp_path, association):
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    store.db.execute('INSERT INTO portfolio_claims VALUES (?,?,?,?,?,?)',
                     ('paper', 'AAPL', 'alpha', '10', '10', '100'))
    announcement = dict(id='ann', ca_type='dividend', ca_sub_type='cash', initiating_symbol='AAPL',
                        ex_date='2026-11-20', payable_date='2026-11-24')
    announcements = [announcement]
    if association == 'missing':
        announcements = []
    elif association == 'missing_ex':
        announcement.pop('ex_date')
    elif association == 'wrong_payment':
        announcement['payable_date'] = '2026-11-25'
    elif association == 'stock':
        announcement['ca_sub_type'] = 'stock'
    elif association == 'missing_subtype':
        announcement.pop('ca_sub_type')
    else:
        announcements.append(dict(announcement, id='other'))
    receipt = dict(id='div', activity_type='DIV', symbol='AAPL',
                   date='2026-11-24', net_amount='1.01', qty='10')
    blocked = CorporateReceiptJournal(store, 'paper').reconcile_account(
        PortfolioExecutor(None, store), announcements=announcements, receipts=[receipt])
    assert blocked == {'AAPL': 'DIVIDEND_ANNOUNCEMENT_ASSOCIATION_REQUIRED'}
    assert CorporateReceiptJournal(store, 'paper').read('div') == receipt
    store.close()


def test_dividend_without_any_saved_owner_is_blocked(tmp_path):
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    receipt = dict(id='div', activity_type='DIV', symbol='AAPL',
                   date='2026-11-24', net_amount='1.01', qty='10')
    assert CorporateReceiptJournal(store, 'paper').reconcile_account(
        PortfolioExecutor(None, store), announcements=[], receipts=[receipt]) == {
            'AAPL': 'DIVIDEND_ENTITLEMENT_OWNERSHIP_REQUIRED'}
    store.close()


def test_receipts_survive_restart_without_interpreting_dividend_qty(tmp_path):
    path = tmp_path / 'portfolio.sqlite3'
    receipt = dict(id='official-DIV', activity_type='DIV', symbol='AAPL',
                   qty='10', net_amount='2.50', date='2026-11-24')
    store = PortfolioStore(path)
    CorporateReceiptJournal(store, 'paper').ingest([receipt])
    store.close()
    store = PortfolioStore(path)
    journal = CorporateReceiptJournal(store, 'paper')
    journal.ingest([receipt])
    assert journal.read(receipt['id']) == receipt
    assert store.db.execute('SELECT COUNT(*) FROM portfolio_claims').fetchone()[0] == 0
    assert store.db.execute('SELECT COUNT(*) FROM portfolio_corporate_actions').fetchone()[0] == 0
    with pytest.raises(ValueError, match='different payload'):
        journal.ingest([dict(id='new-spin', activity_type='SSO', symbol='CHILD', qty='2'),
                        dict(receipt, net_amount='3.00')])
    assert journal.read('new-spin') is None
    assert journal.read(receipt['id']) == receipt
    store.close()
