from dataclasses import asdict

import pytest

from factorlab.trading.shadow_account import ShadowAccount, ShadowPolicy


SYMBOLS = ('A', 'QQQ', 'TQQQ')
PRICES = dict.fromkeys(SYMBOLS, 100.)


def test_signed_reversal_reduces_before_opening_and_charges_calendar_costs():
    book = ShadowAccount(SYMBOLS)
    policy = ShadowPolicy()
    first = book.session('2020-01-03', PRICES, PRICES, PRICES,
                         [('A', 1000.), ('QQQ', -500.)], policy)
    cash = book.cash
    result = book.session('2020-01-06', PRICES, PRICES, PRICES,
                          [('QQQ', 800.), ('A', -1500.)], policy)
    assert [f['effect'] for f in result['fills']] == ['cover_short', 'sell_long', 'buy_long', 'open_short']
    assert result['borrow'] == pytest.approx(50000 * .01 * 3 / 365)
    assert result['financing'] == pytest.approx(max(0., 50000 - cash) * .06 * 3 / 365)
    assert book.quantities['QQQ'] == 300
    assert book.quantities['A'] == -500
    assert first['net_daily'] < 0


def test_opening_clipping_is_not_target_rescaling():
    book = ShadowAccount(SYMBOLS)
    result = book.session('2020-01-03', PRICES, PRICES, PRICES,
                          [('TQQQ', 10000.)], ShadowPolicy())
    assert result['effective_gross'] == pytest.approx(2.1, abs=1e-9)
    assert result['gross'] > .69
    assert book.quantities['TQQQ'] < 2100


def test_restore_and_daily_mark_without_orders():
    book = ShadowAccount(SYMBOLS)
    book.session('2020-01-03', PRICES, PRICES, PRICES, [('A', 1000)], ShadowPolicy())
    restored = ShadowAccount(**asdict(book))
    prices = PRICES | {'A': 110.}
    expected = book.session('2020-01-06', PRICES, prices, prices, [], ShadowPolicy())
    actual = restored.session('2020-01-06', PRICES, prices, prices, [], ShadowPolicy())
    assert actual == expected
    assert actual['net_daily'] > 0
    with pytest.raises(ValueError, match='increase'):
        restored.session('2020-01-06', PRICES, prices, prices, [], ShadowPolicy())


def test_maintenance_latch_survives_partial_liquidation():
    book = ShadowAccount(SYMBOLS)
    book.session('2020-01-03', PRICES, PRICES, PRICES, [('TQQQ', 2000)], ShadowPolicy())
    drift = PRICES | {'TQQQ': 2000.}
    book.session('2020-01-06', PRICES, drift, drift, [], ShadowPolicy())
    assert book.margin_call
    result = book.session('2020-01-07', drift, drift, drift, [('TQQQ', -10)], ShadowPolicy())
    assert result['margin_call']
    assert book.quantities['TQQQ'] == 1990
