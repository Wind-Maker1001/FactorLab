from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import json
import sqlite3

import pytest

from factorlab.research.execution_tca import Benchmark, Context, Evaluation, Observation, analyze_order, analyze_store, write_report
from factorlab.trading.contracts import Market, OrderEvent, OrderIntent, OrderSnapshot, OrderStatus as S, OrderType, Side
from factorlab.trading.state import OrderRecord
from factorlab.trading.storage import dumps

T = datetime(2026, 1, 1, tzinfo=timezone.utc)


def intent(side=Side.BUY):
    return OrderIntent(Market.BINANCE_SPOT, 'BTCUSDT', side, OrderType.MARKET, D(10), None, 'order')


def context(**kwargs):
    return Context('account', 'strategy', 'allocation', 'USDT', 'SYNTHETIC', 'fixture',
                   decision_at=T, decision=Benchmark(D(100), T, 'historical-quote'), fill_history_complete=True, **kwargs)


def observation(quantity, price, fee, *, status=S.PARTIALLY_FILLED, seconds=2, identity='event', role=None):
    return Observation(OrderEvent('order', 'exchange', status, D(quantity), None if price is None else D(price),
                                 T + timedelta(seconds=seconds), 'fixture', identity, D(fee)), role)


@pytest.mark.parametrize('side,sign', [(Side.BUY, 1), (Side.SELL, -1)])
def test_partial_fills_signed_decomposition(side, sign):
    first = observation(4, 101, '.4', identity='first', role='MAKER')
    last = observation(10, 103, '1', status=S.FILLED, seconds=3, identity='last', role='TAKER')
    result = analyze_order(intent(side), [first, first, last], context(arrival=Benchmark(D(102), T + timedelta(seconds=1), 'arrival')))
    assert result['vwap'] == D('102.2')
    assert result['price_cost'] == sign * D(22)
    assert result['delay_price_cost'] == sign * D(20)
    assert result['execution_price_cost'] == sign * D(2)
    assert result['price_cost_bps'] == sign * D(220)
    assert result['fee'] == 1
    assert result['maker_fee'] == D('.4')
    assert result['taker_fee'] == D('.6')
    assert result['explicit_execution_cost'] == sign * D(22) + 1
    assert result['nav_adjustment'] == 0
    assert result['unique_confirmation_count'] == 2


@pytest.mark.parametrize('status,quantity,price', [(S.REJECTED, 0, None), (S.CANCELED, 4, '101')])
def test_opportunity_not_realized_loss(status, quantity, price):
    result = analyze_order(intent(), [observation(quantity, price, 0, status=status)], context(
        evaluation=Evaluation(T, T + timedelta(seconds=10), Benchmark(D(105), T + timedelta(seconds=10), 'predeclared-cut'))))
    assert result['opportunity_cost'] == (10 - quantity) * 5
    assert result['price_cost'] == quantity
    assert result['nav_adjustment'] == 0
    assert result['opportunity_is_counterfactual']


def test_missing_benchmark_and_no_observations():
    result = analyze_order(intent(), [observation(10, 101, 1, status=S.FILLED)], replace(context(), decision=None))
    assert result['price_cost'] is None
    assert result['explicit_execution_cost'] is None
    assert result['fee'] == 1
    assert result['vwap'] == 101
    empty = analyze_order(intent(), [], context())
    assert empty['filled_quantity'] is None
    assert empty['fee'] is None
    assert empty['status'] == 'UNKNOWN'


def test_cumulative_revisions_fail_and_local_clocks_remain_distinct():
    first = observation(4, 101, '.4', identity='first')
    with pytest.raises(ValueError, match='regression'):
        analyze_order(intent(), [first, observation(3, 101, '.3', identity='second', seconds=3)], context())
    with pytest.raises(ValueError, match='conflicting duplicate'):
        analyze_order(intent(), [first, observation(5, 101, '.4', identity='first')], context())
    with pytest.raises(ValueError, match='budget'):
        analyze_order(intent(), [first, first], context(), max_events=1)
    result = analyze_order(intent(), [first], context(submitted_at=T + timedelta(seconds=1),
                           acknowledged_at=T + timedelta(seconds=3), first_fill_received_at=T + timedelta(seconds=4)))
    assert result['submission_to_acknowledgment_local_ms'] == 2000
    assert result['acknowledgment_to_first_fill_received_local_ms'] == 1000
    assert result['first_fill_event_at'] == T + timedelta(seconds=2)


def test_missing_prefix_does_not_spread_last_incremental_price_over_history():
    latest = observation(4, 101, '.4')
    ctx = replace(context(), fill_history_complete=False)
    unknown = analyze_order(intent(), [latest], ctx)
    assert unknown['filled_quantity'] == 4
    assert unknown['fee'] == D('.4')
    assert unknown['vwap'] is None
    assert unknown['price_cost'] is None
    authoritative = Observation(replace(latest.event, cumulative_filled_notional=D(400)))
    known = analyze_order(intent(), [authoritative], ctx)
    assert known['vwap'] == 100
    assert known['price_cost'] == 0
    assert known['maker_fee'] is None
    assert unknown['fills'][0]['prefix_unresolved']
    assert unknown['fills'][0]['quantity'] is None
    canceled = Observation(replace(latest.event, status=S.CANCELED, event_id='cancel',
                                   event_time=T + timedelta(seconds=3), fill_price=None))
    retained = analyze_order(intent(), [authoritative, canceled], ctx)
    assert retained['filled_notional'] == 400
    assert retained['vwap'] == 100
    subsequent = observation(10, 103, '1', status=S.FILLED, seconds=4, identity='later')
    extended = analyze_order(intent(), [authoritative, subsequent], ctx)
    assert extended['filled_notional'] == 1018
    assert extended['price_cost'] == 18
    assert extended['fills'][1]['quantity'] == 6


def test_contract_multiplier_scales_money_not_vwap_or_bps():
    result = analyze_order(intent(), [observation(10, 101, 1, status=S.FILLED)],
                           replace(context(), multiplier=D(5)))
    assert result['filled_notional'] == 5050
    assert result['price_cost'] == 50
    assert result['vwap'] == 101
    assert result['price_cost_bps'] == 100
    assert result['explicit_execution_cost'] == 51


def test_no_future_benchmark_or_posthoc_opportunity():
    with pytest.raises(ValueError, match='existed'):
        replace(context(), decision=Benchmark(D(100), T + timedelta(seconds=1), 'future'))
    with pytest.raises(ValueError, match='declared'):
        context(evaluation=Evaluation(T + timedelta(seconds=1), T + timedelta(seconds=10),
                                     Benchmark(D(105), T + timedelta(seconds=10), 'quote')))


@pytest.mark.parametrize('incremental', [False, True])
def test_readonly_store_and_disk_statistics(tmp_path, incremental):
    path = tmp_path / 'source.sqlite'
    first = observation(4, 101, '.4', identity='first')
    last = observation(10, 103, '1', status=S.FILLED, seconds=3, identity='last')
    record = OrderRecord(OrderSnapshot(intent(), S.FILLED, D(10), D(1), 'exchange'), T, D(999))
    # The reservation price must never become a decision benchmark.
    from factorlab.trading.paper import PaperState
    state = PaperState(Market.BINANCE_SPOT, 'account', {}, {'USDT': D(10000)}, D('.001'))
    state.orders['order'] = record
    state.confirmations.update(first=first.event, last=last.event)
    from factorlab.trading.storage import PaperStore
    store = PaperStore(path, continuous_capacity=incremental)
    store.save(state)
    store.db.close()
    before = path.read_bytes()
    with pytest.raises(ValueError, match='budget'):
        list(analyze_store(path, context(), max_row_bytes=1, max_snapshot_bytes=1))
    ctx = replace(context(), decision=None)
    for run in range(2):
        results = list(analyze_store(path, ctx))
        assert results[0]['price_cost'] is None
        assert results[0]['snapshot_quantity_and_fee_reconciled']
        assert results[0]['fee'] == 1
        write_report(iter(results), tmp_path / f'report-{run}')
    assert path.read_bytes() == before
    group = json.loads((tmp_path / 'report-0' / 'groups.jsonl').read_text())
    assert group['known_counts']['price_cost'] == 0
    assert group['known_sums']['price_cost'] is None
    assert group['known_sums']['fee'] == '1'
    fills = [json.loads(line) for line in (tmp_path / 'report-0' / 'fills.jsonl').read_text().splitlines()]
    assert [D(row['quantity']) for row in fills] == [4, 6]
    assert [D(row['fee']) for row in fills] == [D('.4'), D('.6')]
    assert [row['event_id'] for row in fills] == ['first', 'last']


def test_zero_and_negative_cost_distributions_and_coverage(tmp_path):
    zero = analyze_order(intent(), [observation(10, 100, 0, status=S.FILLED)], context())
    negative = analyze_order(intent(Side.SELL), [observation(10, 101, 0, status=S.FILLED)], context())
    # Same-side rows to exercise the common group.
    negative['side'] = 'BUY'
    negative['client_order_id'] = 'negative'
    unknown = dict(zero, client_order_id='unknown', price_cost=None, price_cost_bps=None, decision_filled_notional=None)
    write_report(iter([zero, negative, unknown]), tmp_path / 'report')
    group = json.loads((tmp_path / 'report' / 'groups.jsonl').read_text())
    assert group['price_cost_bps_known_orders'] == 2
    assert group['price_cost_bps_quantiles']['p50'] == -100
    assert D(group['weighted_price_cost_bps']) == -50
    assert group['known_counts']['price_cost'] == 2
