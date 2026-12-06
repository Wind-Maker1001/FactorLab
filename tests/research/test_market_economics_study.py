from dataclasses import replace
from decimal import Decimal
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from factorlab.data.exchange_history import Contract
from factorlab.experiments.market_economics import validate_definition
from factorlab.research.market_economics.data import VenueData
from factorlab.research.market_economics.study import run_study


def venue(name, prices=(100, 100, 110, 120)):
    symbol = 'BTC_USDT' if name == 'gate' else 'BTCUSDT'
    contract = Contract(name, symbol, 'BTC', 'USDT', 'USDT', True,
                        '0.0001' if name == 'gate' else '1', 'BTC')
    times = pd.date_range('2026-01-01', periods=len(prices), freq='h', tz='UTC')
    bars = pd.DataFrame(dict(open_time=times, close_time=times + pd.Timedelta(hours=1) - pd.Timedelta(milliseconds=1),
        open=prices, high=prices, low=prices, close=prices, volume=[100] * len(prices)))
    # One flat inception event, a settlement simultaneous with entry, then irregular held events.
    funding = pd.DataFrame(dict(funding_time=[times[0] + pd.Timedelta(seconds=3), times[1],
            times[2] + pd.Timedelta(minutes=30), times[3]],
        funding_rate=['0.001', '0.002', '0.003', '-0.001'], mark_price=[None] * 4))
    return VenueData(contract, bars, funding, {'historical_rules_verified': False}, {}, {}, 'f' * 64)


def definition():
    return dict(schema_version=1, venues=[dict(venue=v.contract.venue, version=v.version,
        symbol=v.contract.instrument_id) for v in [venue('gate'), venue('bitget')]],
        base_quantity='1', capital_per_venue='10000', report_currency='USD',
        directions=[[1, -1]], scenarios=[dict(id='explicit', fee_rate='0', impact_bps='0',
            financing_apr='0', borrow_apr='0', cash_interest_apr='0', base_lot='0.0001',
            price_tick='0.1', exposure_multiplier='1', report_fx=None)])


def test_asynchronous_funding_all_events_and_existing_nav():
    gate, bitget = venue('gate'), venue('bitget')
    shifted = bitget.funding.copy()
    shifted.loc[2, 'funding_time'] += pd.Timedelta(seconds=7)
    result = run_study([gate, replace(bitget, funding=shifted)], validate_definition(definition()))
    case = result['cases'][0]
    long, short = case['legs']
    assert len(long['funding_events']) == len(short['funding_events']) == 4
    assert result['shared_funding_times'] == 3
    assert [Decimal(e['amount']) for e in long['funding_events']] == [0, 0, Decimal('-0.30'), Decimal('0.11')]
    assert Decimal(long['price_pnl']) == 20
    assert Decimal(short['price_pnl']) == -20
    assert Decimal(long['funding']) == -Decimal(short['funding'])
    assert abs(Decimal(long['nav_residual'])) < Decimal('1e-8')
    assert case['report_value'] is None
    assert case['qualification'] == 'DATA_LIMITED'
    assert Decimal(case['final_economic_nav']) == 20000


def test_costs_and_fx_are_separate_and_close():
    d = definition()
    d['scenarios'][0].update(fee_rate='0.001', impact_bps='5', financing_apr='0.05',
                              borrow_apr='0.03', report_fx={'start': '1', 'end': '0.98'})
    case = run_study([venue('gate'), venue('bitget')], validate_definition(d))['cases'][0]
    for leg in case['legs']:
        assert Decimal(leg['fees']) > 0
        assert Decimal(leg['impact_embedded_in_price']) > 0
        assert Decimal(leg['reference_price_pnl']) - Decimal(leg['impact_embedded_in_price']) == Decimal(leg['price_pnl'])
        assert Decimal(leg['scenario_economic_nav']) == (Decimal(leg['account_nav'])
                - Decimal(leg['financing_cost']) - Decimal(leg['borrow_cost']))
    assert Decimal(case['legs'][0]['borrow_cost']) == 0
    assert Decimal(case['legs'][1]['borrow_cost']) > 0
    assert abs(Decimal(case['report_value']) - Decimal('20000') - Decimal(case['report_asset_pnl']) - Decimal(case['report_fx_pnl'])) < Decimal('1e-20')


def test_missing_event_not_filled_or_dropped_from_other_venue():
    a, b = venue('gate'), venue('bitget')
    b = replace(b, funding=b.funding.drop(index=2))
    result = run_study([a, b], definition())
    legs = result['cases'][0]['legs']
    assert len(legs[0]['funding_events']) == 4
    assert len(legs[1]['funding_events']) == 3
    assert Decimal(legs[0]['funding']) != -Decimal(legs[1]['funding'])


def test_empty_funding_keeps_unknown_historical_cashflows():
    a, b = venue('gate'), venue('bitget')
    a = replace(a, funding=a.funding.iloc[:0])
    case = run_study([a, b], definition())['cases'][0]
    assert case['legs'][0]['funding_events'] == []
    assert case['legs'][0]['historical_actual_funding'] is None
    assert case['legs'][0]['historical_actual_net_return'] is None


def test_settlement_mark_and_outside_window_are_preserved():
    a, b = venue('gate'), venue('bitget')
    funding = a.funding.copy()
    funding.loc[2, 'mark_price'] = '125'
    funding.loc[len(funding)] = [a.bars.open_time.iloc[-1] + pd.Timedelta(days=1), '0.1', '150']
    a = replace(a, funding=funding)
    long = run_study([a, b], definition())['cases'][0]['legs'][0]
    assert Decimal(long['funding_events'][2]['amount']) == Decimal('-0.375')
    assert long['funding_events'][2]['price_evidence'] == 'OBSERVED_SETTLEMENT_MARK'
    assert long['funding_events'][-1]['amount'] is None
    assert long['funding_events'][-1]['cashflow_evidence'] == 'OUTSIDE_DECLARED_ACCOUNT_WINDOW'


def test_fx_observation_requires_pair_time_and_availability():
    from factorlab.research.market_economics.attribution import Amount, FXObservation, observed_value
    at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    source = FXObservation('USDT', 'USD', Decimal('0.98'), at, at + timedelta(seconds=1), 'source', 'v1')
    balance = Amount(Decimal('100'), 'USDT')
    assert observed_value(balance, 'USD', at=at, observation=None).value is None
    assert observed_value(balance, 'USD', at=at, observation=source, known_at=at).value is None
    assert observed_value(balance, 'USD', at=at + timedelta(hours=1), observation=source).value is None
    assert observed_value(balance, 'USD', at=at, observation=source).value == 98


def test_sparse_grids_and_swapped_identities_rejected():
    a, b = venue('gate'), venue('bitget')
    sparse = [replace(v, bars=v.bars.drop(index=1)) for v in [a, b]]
    with pytest.raises(ValueError, match='complete hourly'):
        run_study(sparse, definition())
    with pytest.raises(ValueError, match='ordered economic identities'):
        run_study([b, a], definition())
    d = definition()
    d['venues'][0]['symbol'] = 'BITGET__BTCUSDT'
    with pytest.raises(ValueError, match='declared venue'):
        validate_definition(d)


def test_invalid_scenario_and_unsupported_account_economics_fail():
    d = definition()
    d['scenarios'][0]['fee_rate'] = 'NaN'
    with pytest.raises(ValueError):
        validate_definition(d)
    b = venue('bitget')
    b = replace(b, contract=replace(b.contract, settle_asset='BTC'))
    with pytest.raises(ValueError, match='linear USDT'):
        run_study([venue('gate'), b], definition())
