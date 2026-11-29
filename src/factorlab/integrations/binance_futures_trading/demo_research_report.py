"""Read-only research observations from the original capital and order journals."""
from collections import deque
from decimal import Decimal as D
import json

from factorlab.trading import Side
from factorlab.trading.realtime import identity
from factorlab.trading.storage import decode
from .demo_grid_context import native_orders

PREFIX = 'demo:research-observation:'
ZERO = D(0)


def performance_point(values, previous=None, *, capital_observations=()):
    """Chain marked NAV excluding capital transfers; retain the observation baseline."""
    if previous is None:
        return dict(values, started_at=values['observed_at'], baseline=dict(values),
                    return_index=D(1), peak_index=D(1), max_drawdown=ZERO)
    from factorlab.trading.capital_performance import build_capital_performance
    period = build_capital_performance(initial_capital=previous['nav'], started_at=previous['observed_at'],
        observations=capital_observations, current=(values['observed_at'], values['nav']))
    index = (previous['return_index'] * (1+period.twr)
             if period.twr is not None and previous['return_index'] is not None else None)
    peak = max(previous['peak_index'], index) if index is not None else previous['peak_index']
    drawdown = max(previous['max_drawdown'], 1-index/peak) if index is not None else None
    return dict(values, started_at=previous['started_at'], baseline=previous['baseline'],
                return_index=index, peak_index=peak, max_drawdown=drawdown)


def execution_statistics(intents, events, at):
    """Use cumulative original confirmations once; durations are quantity-weighted FIFO."""
    cumulative, lots = {}, {}
    filled_ids = set()
    closed_quantity, weighted_seconds = ZERO, ZERO
    for event in events:
        if event.client_order_id not in intents:
            continue
        key = event.client_order_id
        delta = event.cumulative_filled_quantity - cumulative.get(key, ZERO)
        cumulative[key] = event.cumulative_filled_quantity
        if not delta:
            continue
        filled_ids.add(key)
        intent = intents[key]
        queue = lots.setdefault(intent.instrument_id, deque())
        if intent.side == Side.BUY:
            queue.append((event.event_time, delta))
        else:
            remaining = delta
            while remaining:
                opened_at, quantity = queue.popleft()
                closed = min(quantity, remaining)
                weighted_seconds += closed * D(str((event.event_time-opened_at).total_seconds()))
                closed_quantity += closed
                remaining -= closed
                if quantity > closed:
                    queue.appendleft((opened_at, quantity-closed))
    ages = [(at-opened_at).total_seconds() for queue in lots.values() for opened_at, _ in queue]
    return dict(submitted_orders=len(intents), orders_with_fills=len(filled_ids),
        order_fill_rate=D(len(filled_ids))/len(intents) if intents else None,
        filled_quantity=sum(cumulative.values(), ZERO),
        closed_holding_seconds=weighted_seconds/closed_quantity if closed_quantity else None,
        oldest_open_holding_seconds=max(ages) if ages else None)


def observe(host):
    runtimes = {key:runtime for key,(runtime, _) in host.owner.instances.items()
        if runtime.strategy.binding['configuration'].get('lifecycle') == 'F11_F08'}
    if not runtimes:
        return None
    store = host.owner.execution.store
    if not hasattr(host, 'research_observation'):
        row = store.db.execute('SELECT payload FROM events WHERE id LIKE ? ORDER BY rowid DESC LIMIT 1',
            (PREFIX+'%',)).fetchone()
        host.research_observation = None if row is None else decode(json.loads(row[0]))
    previous = host.research_observation
    at = host.session._now()
    last_attempt = getattr(host, 'research_observation_status', previous)
    if last_attempt is not None and (at-last_attempt['observed_at']).total_seconds() < 60:
        return previous
    executor = host.owner.execution.executor
    funds = host.session.adapter.read_facts(sync_funding=True).usdt()
    account_id = host.session.adapter.account_id
    portfolio = executor.portfolio_risk_snapshot(account_id,
        official_equity=funds['walletBalance']+funds['unrealizedProfit'])
    snapshot = portfolio.capital
    host.research_observation_status = dict(observed_at=at, reconciled=snapshot.reconciled,
        incomplete_instances=[value.capital.strategy_id for value in snapshot.strategies if not value.complete],
        risk_missing=list(portfolio.missing))
    if not snapshot.reconciled or host.research_observation_status['incomplete_instances']:
        return previous
    old_instances = {} if previous is None else previous['instances']
    result = dict(observed_at=at, currency='USDT', instances={}, logical_strategies={})
    reports = result['instances']
    original_events = [event for _,event in host.session.controller.store.order_events()]
    capital_events = [(cursor, decode(json.loads(raw))['result']) for cursor,raw in
        executor.store.db.execute('SELECT rowid,payload FROM capital_events WHERE account=? ORDER BY rowid',
                                  (account_id,))]
    for instance_id,runtime in runtimes.items():
        risk = next(value for value in snapshot.strategies if value.capital.strategy_id == instance_id)
        _,cash_in,cash_out,_ = executor.store.capital_balance(account_id, instance_id)
        values = dict(observed_at=at, nav=risk.nav, allocated=risk.capital.capital,
            net_capital_flow=cash_in-cash_out, realized_pnl=risk.realized_pnl,
            unrealized_pnl=risk.unrealized_pnl, execution_fees=risk.fees, funding=risk.funding)
        old = old_instances.get(instance_id)
        if old is not None and old['package_id'] != runtime.package_id:
            old = None
        flows = []
        if old is not None:
            for cursor,event in capital_events:
                if cursor <= old['capital_cursor'] or not event.applied:
                    continue
                if event.source == instance_id:
                    flows.append((event.observed_at, event.source_equity, -event.applied))
                if event.destination == instance_id:
                    flows.append((event.observed_at, event.destination_equity, event.applied))
        point = performance_point(values, old, capital_observations=flows)
        point['capital_cursor'] = capital_events[-1][0] if capital_events else 0
        mapping = native_orders(store, runtime.store.binding(), runtime.package_id)
        intents = {client:host.session.gateway.state.orders[client].snapshot.intent
            for client in mapping.values() if client in host.session.gateway.state.orders}
        point.update(execution_statistics(intents, original_events, at))
        point.update(package_id=runtime.package_id, strategy_id=runtime.strategy.spec.strategy_id,
            capital_utilization=(risk.occupied+risk.capital.reserved)/risk.nav if risk.nav > ZERO else None,
            runtime=host.instance_status[instance_id])
        checkpoint = runtime.store.checkpoint()
        if checkpoint is not None:
            point['cycle'] = checkpoint.get('cycle')
            if point['cycle'] is not None:
                point['cycle'] = {key:value for key,value in point['cycle'].items() if key != 'deployment'}
        family = runtime.strategy.package_manifest['evidence']['research_family']
        point['research_family'] = family
        result['logical_strategies'].setdefault(family, []).append(instance_id)
        reports[instance_id] = point
    wallet_delta = sum((value.wallet-value.capital.capital for value in snapshot.strategies), ZERO)
    account_values = dict(observed_at=at,
        nav=funds['walletBalance']+funds['unrealizedProfit'],
        realized_pnl=sum((value.realized_pnl for value in snapshot.strategies), ZERO),
        unrealized_pnl=sum((value.unrealized_pnl for value in snapshot.strategies), ZERO),
        execution_fees=sum((value.fees for value in snapshot.strategies), ZERO),
        funding=sum((value.funding for value in snapshot.strategies), ZERO))
    baseline = account_values if previous is None else previous['account']['baseline']
    result['account'] = dict(account_values, baseline=baseline,
        drawdown=portfolio.drawdown, daily_loss=portfolio.daily_loss, rolling_loss=portfolio.rolling_loss,
        risk_missing=list(portfolio.missing), official_wallet=funds['walletBalance'],
        official_equity=funds['walletBalance']+funds['unrealizedProfit'],
        official_available=funds['availableBalance'], allocated=snapshot.allocated, budget=snapshot.budget,
        unattributed_cash=funds['walletBalance']-sum((value.wallet for value in snapshot.strategies), ZERO),
        wallet_reconciliation_residual=(funds['walletBalance']-host.fresh_capital['official_wallet']-wallet_delta
            if host.fresh_capital is not None else None),
        unrealized_reconciliation_residual=funds['unrealizedProfit']-sum(
            (value.unrealized_pnl for value in snapshot.strategies), ZERO))
    result['cash_baseline'] = dict(return_index=D(1), realized_pnl=ZERO, execution_fees=ZERO,
        funding=ZERO, max_drawdown=ZERO, execution='NON_TRADING_COUNTERFACTUAL_USDT')
    store.record_metadata(PREFIX+identity((at, sorted((key,value.package_id) for key,value in runtimes.items()))), result)
    host.research_observation = result
    return result
