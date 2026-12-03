"""Frozen policy switches share Grid authority and historical funding cashflows."""
from copy import deepcopy
from dataclasses import replace

import pandas as pd
import pytest

from factorlab.experiments.grid_paper import run_experiment
from factorlab.experiments.grid_regime_budget import FrozenScheduleBudgetPolicy, make_schedule_budget_factory
from factorlab.strategies.grid_execution import D
from factorlab.trading.contracts import Side, OrderStatus as S
from tests.research.test_grid_execution import setup, event, observe, report, make_controller, paper_observe
from tests.research.test_grid_regime_budget import budget


def schedule(weights=(1., 1., 1.), entries=None, pause=None):
    return pd.DataFrame(dict(target_weight=weights, entry_factor=entries or weights,
        pause_buys=pause or [False] * len(weights), state=['external'] * len(weights)),
        index=pd.date_range('2026-01-01', periods=len(weights), tz='UTC'))


def scheduled(frame, **changes):
    core, account = setup(**changes)
    factory = make_schedule_budget_factory(frame, [100.] * 25)
    return factory(core.config, core.rules, deployment_id=core.deployment_id,
        account_id=core.account_id, market=core.market, instrument_id=core.instrument_id,
        initial_equity=core.initial_equity), account


def test_schedule_exact_lookup_frozen_copy_and_identity():
    frame = schedule()
    policy = FrozenScheduleBudgetPolicy(frame)
    assert deepcopy(policy) is policy
    frame.iloc[0, 0] = .25
    bars = pd.DataFrame(dict(symbol=['TEST']))
    assert policy.generate_targets(bars, [pd.Timestamp('2026-01-01')]).target_weight.iloc[0] == 1
    with pytest.raises(KeyError):
        policy.generate_targets(bars, [pd.Timestamp('2026-01-01 01:00')])
    first, _ = scheduled(schedule())
    second, _ = scheduled(schedule((1., .5, 1.)))
    assert first.deployment() != second.deployment()


def test_neutral_schedule_matches_original_budget_without_reset():
    original, account = budget(initial_inventory=0)
    engine, _ = scheduled(schedule(), initial_inventory=0)
    for n in range(1, 4):
        observe(original, event(n), account)
        observe(engine, event(n), account)
        assert engine.orders == original.orders
        assert engine.cancellations == original.cancellations
        assert engine.state == original.state
    assert engine.delivery == 3 and len(engine.budget_events) == 3


def test_switch_cancellation_fill_race_full_exit_terminal():
    engine, account = scheduled(schedule((1., .25, 1.)), initial_inventory=0, max_inventory=2)
    observe(engine, event(1), account)
    key = next(iter(engine.orders))
    report(engine, key, S.SUBMITTED, 0, account, 'accepted')
    observe(engine, event(2), account)
    assert key in engine.cancellations
    partial = replace(account, inventory=D(1), committed=D(80), turnover=D(80))
    report(engine, key, S.PARTIALLY_FILLED, 1, partial, 'partial', '80')
    assert engine.state == 'EXITING' and engine.reason == 'REGIME_INVENTORY_BUDGET'
    report(engine, key, S.CANCELED, 1, partial, 'canceled')
    sell = next(o for o in engine.active if o.intent.side == Side.SELL)
    assert sell.intent.quantity == 1 and sell.intent.reduce_only
    report(engine, sell.intent.client_order_id, S.SUBMITTED, 0, partial, 'exit-accepted')
    flat = replace(partial, inventory=D(0), committed=D(0), turnover=D(180))
    report(engine, sell.intent.client_order_id, S.FILLED, 1, flat, 'exit-filled', '100')
    observe(engine, event(3), flat)
    assert engine.state == 'EXITED' and not engine.active
    assert len(engine.budget_events) == 3


def test_schedule_checkpoint_rejects_different_definition(tmp_path):
    engine, _ = scheduled(schedule(), initial_inventory=0, initial_cash=1000)
    controller = make_controller(tmp_path / 'schedule.sqlite', engine.market)
    paper_observe(engine, controller, event(1))
    same, _ = scheduled(schedule(), initial_inventory=0, initial_cash=1000)
    same.restore(controller)
    assert same.budget_events == engine.budget_events
    changed, _ = scheduled(schedule((1., .5, 1.)), initial_inventory=0, initial_cash=1000)
    with pytest.raises(ValueError):
        changed.restore(controller)


def test_historical_funding_prior_holdings_and_cash_conservation():
    core, _ = setup(initial_inventory=0, initial_cash=1000)
    times = pd.date_range('2026-01-01', periods=3, freq='h', tz='UTC')
    bars = [dict(id=str(i), time=time.isoformat(), price=price, close=price,
        high=price+1, low=price-1, volume=20, completed_bar=True)
        for i, (time, price) in enumerate(zip(times, [100, 90, 90]))]
    kwargs = dict(bars=bars, config=core.config, rules=core.rules, capital=1100,
        fee_rate='.001', slippage=0, market=core.market, instrument_id=core.instrument_id,
        interval='1h', in_memory_store=True, return_artifacts=True)
    funding = pd.DataFrame(dict(timestamp=times, rate=['0', '-.02', '.01'],
                               mark_price=[100, 100, 100]))
    _, base = run_experiment(None, **kwargs)
    _, actual = run_experiment(None, funding=funding, **kwargs)
    quantity = D(base['daily'].inventory.iloc[1])
    assert quantity > 0
    amount = -quantity  # Last settlement: quantity * 100 * .01, before current fills.
    assert [ev.amount for ev in actual['funding_events']] == [amount]
    assert actual['daily'].funding.tolist() == [0., 0., float(amount)]
    assert actual['daily'].cash.iloc[-1] == pytest.approx(base['daily'].cash.iloc[-1] + float(amount))
    assert actual['daily'].equity.iloc[-1] == pytest.approx(base['daily'].equity.iloc[-1] + float(amount))
    assert actual['daily'].realized_gross.tolist() == pytest.approx(base['daily'].realized_gross.tolist())
    assert actual['daily'].fee.sum() == base['daily'].fee.sum() > 0
    assert actual['daily'].cash.iloc[-1] == pytest.approx(1100 + actual['daily'].realized_gross.iloc[-1]
        - actual['daily'].fee.sum() + actual['daily'].funding.sum())
    assert len(actual['funding_ledger']) == 3
    assert base['result']['funding'] == 'NOT_SIMULATED'
    with pytest.raises(ValueError, match='zero initial inventory'):
        run_experiment(None, funding=funding, **(kwargs | dict(config=replace(core.config, initial_inventory=1))))

    # Two distinct millisecond settlements and a fill-time tie use the same
    # carried holdings; events outside the observation window are excluded.
    tie = times[-1] + pd.Timedelta(hours=1) - pd.Timedelta(microseconds=1)
    instants = [times[0]-pd.Timedelta(milliseconds=1),
        times[1]+pd.Timedelta(milliseconds=1),
        times[-1]+pd.Timedelta(milliseconds=1),
        times[-1]+pd.Timedelta(milliseconds=2), tie,
        times[-1]+pd.Timedelta(hours=1)]
    interbar = pd.DataFrame(dict(timestamp=instants, rate='.01', mark_price=100))
    _, settled = run_experiment(None, funding=interbar, **kwargs)
    events = settled['funding_events']
    assert [pd.Timestamp(ev.event_time) for ev in events] == instants[2:5]
    assert len({ev.event_id for ev in events}) == 3
    assert [ev.amount for ev in events] == [amount] * 3
    assert settled['daily'].funding.tolist() == [0., 0., float(amount*3)]
    assert settled['funding_ledger'].timestamp.tolist() == instants[1:5]
    assert [D(value) for value in settled['funding_ledger'].quantity] == [D(0), quantity, quantity, quantity]
    assert settled['daily'].equity.iloc[-1] == pytest.approx(base['daily'].equity.iloc[-1] + float(amount*3))
    assert settled['daily'].cash.iloc[-1] == pytest.approx(base['daily'].cash.iloc[-1] + float(amount*3))
