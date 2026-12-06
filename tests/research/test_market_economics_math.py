from dataclasses import replace
from datetime import datetime, timezone, timedelta
from decimal import Decimal as D, ROUND_FLOOR, ROUND_CEILING, ROUND_HALF_EVEN
from fractions import Fraction

import pytest

from factorlab.data.exchange_history import Contract
from factorlab.research.market_economics import (
    Amount, EconomicTerms, FundingObservation, QuantityUnit, TermsEvidence, base_to_native, order_constraints,
    decompose_fx, decompose_price, funding_cashflow, holding_cost, native_to_base,
    normalize_market_quantity, notional, price_pnl, reconcile_nav,
    round_to_increment, value_in_currency,
)


AT = datetime(2025, 1, 1, tzinfo=timezone.utc)


def terms(linear=True):
    contract = Contract('okx', 'BTCUSDT' if linear else 'BTCUSD', 'BTC',
                        'USDT' if linear else 'USD', 'USDT' if linear else 'BTC',
                        linear, '0.01' if linear else '100', 'BTC' if linear else 'USD')
    return EconomicTerms(contract, 'v1', TermsEvidence('archive', 'v1', AT, AT, None, True),
                         'BTC', contract.settle_asset, 'linear' if linear else 'inverse',
                         QuantityUnit.CONTRACTS, 'TRADING', AT, None, D('0.25'), D('1'), D('5'))


@pytest.mark.parametrize('sign', [1, -1])
def test_linear_multiplier_and_signed_pnl_with_fees(sign):
    t = terms()
    q = D(3 * sign)
    assert native_to_base(q, D(20000), t) == D('0.03') * sign
    assert notional(q, D(20000), t) == D(600)
    expected = Fraction(3 * sign, 100) * (22000 - 20000)
    pnl = price_pnl(q, D(20000), D(22000), t)
    assert Fraction(pnl) == expected
    result = reconcile_nav(D(1000), D(1000) + pnl - D('1.2'), external_flow=D(0),
                           components={'price': pnl, 'fees': D('-1.2')})
    assert result.residual == 0


@pytest.mark.parametrize('sign', [1, -1])
def test_inverse_fixed_face_and_base_settled_pnl(sign):
    t = terms(False)
    q = D(3 * sign)
    assert native_to_base(q, D(20000), t) == D('0.015') * sign
    assert notional(q, D(20000), t) == D(300)
    expected = Fraction(300 * sign) * (Fraction(1, 20000) - Fraction(1, 25000))
    assert Fraction(price_pnl(q, D(20000), D(25000), t)) == expected
    assert price_pnl(q, D(25000), D(20000), t) == -price_pnl(q, D(20000), D(25000), t)


def test_conversion_back_to_native_and_order_filters():
    for t in (terms(), terms(False), replace(terms(), quantity_unit=QuantityUnit.BASE)):
        assert base_to_native(native_to_base(D(3), D(20000), t), D(20000), t) == 3
    assert order_constraints(D('1.5'), D('100.1'), terms()) == dict(
        quantity_on_lot=False, price_on_tick=False, meets_min_notional=False)
    unknown = replace(terms(), tick_size=None, lot_size=None, min_notional=None)
    assert order_constraints(D('1.5'), D('100.1'), unknown) == dict(
        quantity_on_lot=None, price_on_tick=None, meets_min_notional=None)


def test_exact_non_power_of_ten_rounding():
    assert round_to_increment(D('1.24'), D('.25')) == D('1.00')
    assert round_to_increment(D('-1.24'), D('.25'), rounding=ROUND_FLOOR) == D('-1.25')
    assert round_to_increment(D('1.01'), D('.25'), rounding=ROUND_CEILING) == D('1.25')
    assert round_to_increment(D('1.125'), D('.25'), rounding=ROUND_HALF_EVEN) == D('1.00')
    assert round_to_increment(D('1.375'), D('.25'), rounding=ROUND_HALF_EVEN) == D('1.50')


def test_terms_observation_is_not_historical_validity():
    t = terms()
    observed_only = replace(t, evidence=TermsEvidence('current API', 'v2', AT))
    assert not observed_only.qualifies(AT)
    assert not normalize_market_quantity(D(10), D(20000), observed_only, at=AT).qualified
    later = replace(t, evidence=replace(t.evidence, observed_at=AT + timedelta(days=1)))
    assert later.qualifies(AT)
    assert not later.qualifies(AT, known_at=AT)
    expired = replace(t, expiry_at=AT + timedelta(days=1))
    assert not expired.qualifies(AT + timedelta(days=1))
    assert normalize_market_quantity(D(10), None, t, at=AT).base is None
    normal = normalize_market_quantity(D(10), D(20000), t, at=AT)
    assert (normal.base, normal.quote, normal.base_asset) == (D('.1'), D(2000), 'BTC')


def test_native_units_do_not_apply_multiplier_twice():
    t = replace(terms(), quantity_unit=QuantityUnit.BASE)
    assert native_to_base(D(2), D(10), t) == 2
    assert price_pnl(D(2), D(10), D(12), t) == 4
    inverse = replace(terms(False), quantity_unit=QuantityUnit.QUOTE)
    assert native_to_base(D(100), D(20000), inverse) == D('.005')
    assert notional(D(100), D(20000), inverse) == 100


def test_funding_holding_and_stablecoin_unknowns():
    observed = FundingObservation(D('.001'), 'USDT', 'archive')
    assert funding_cashflow(observed).value is None
    confirmed = Amount(D('-2'), 'USDT')
    assert funding_cashflow(observed, confirmed=confirmed) == confirmed
    assert holding_cost('USDT').value is None
    assert holding_cost('USDT', confirmed=D(0)).value == 0
    assert value_in_currency(confirmed, 'USD').value is None
    assert value_in_currency(confirmed, 'USD', fx=D('.98')).value == D('-1.96')


def test_fx_exact_cross_term_and_price_hierarchy():
    parts = decompose_fx(D(100), D(120), D('1.1'), D('1.3'))
    assert (parts.local, parts.fx, parts.cross, parts.total) == (D(22), D(20), D(4), D(46))
    assert Fraction(parts.total) == Fraction(120) * Fraction('1.3') - Fraction(100) * Fraction('1.1')
    price = decompose_price(D(30), D(24))
    assert (price.price, price.reference, price.basis) == (D(30), D(24), D(6))
    with pytest.raises(ValueError, match='children'):
        reconcile_nav(D(0), D(30), external_flow=D(0), components={'price': D(30), 'basis': D(6)})


def test_nav_external_flow_signed_costs_and_unknowns():
    result = reconcile_nav(D(100), D(160), external_flow=D(50),
                           components={'price': D(15), 'funding': D(-2), 'fees': D(-3)})
    assert (result.economic_change, result.attributed, result.residual) == (D(10), D(10), D(0))
    unknown = reconcile_nav(D(100), D(160), external_flow=D(50), components={'holding': None})
    assert unknown.residual is None and unknown.unknown_components == ('holding',)
