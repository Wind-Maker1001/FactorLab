"""Capture GET-only Demo admission evidence without enabling a trading campaign."""

import argparse
from decimal import Decimal as D, InvalidOperation, ROUND_CEILING
from datetime import datetime, timezone
import json
from pathlib import Path

from .demo_cli import load_bound_credential
from .demo_credentials import DemoCredentialStore
from .demo_preflight import inspect_demo
from .protocol import Environment, SafetyBlocked


def preflight(store):
    """Verify the persisted credential/account binding against signed Demo reads.

    The returned admission remains blocked: account read permission and canTrade
    do not establish API-key write permission or authorize a new experiment.
    """
    binding, credential = load_bound_credential(store)
    if credential.environment is not Environment.DEMO:
        raise SafetyBlocked('Demo credentials required')
    observation = inspect_demo(credential)
    account = observation['checks']['account_id']
    identity_verified = account['eligible'] is True and account['value'] == binding['account_id']
    if account['eligible'] is True and not identity_verified:
        raise SafetyBlocked('persisted Demo account binding mismatch')
    return dict(
        observed_at=datetime.now(timezone.utc),
        source='BINANCE_DEMO_GET_ONLY',
        statuses=(['DEMO_ENVIRONMENT_VERIFIED'] if identity_verified else [])
        + ['BLOCKED_AUTHORIZATION', 'REAL_DEMO_FILL_NOT_VERIFIED'],
        credential_binding_verified=identity_verified,
        execution_admission='BLOCKED',
        blockers=['EXPERIMENT_SPECIFIC_WRITE_AUTHORIZATION_NOT_ESTABLISHED',
                  'API_KEY_TRADE_PERMISSION_NOT_ESTABLISHED', 'REAL_TRADE_RECEIPTS_MISSING'],
        observation=observation,
    )


def acceptance_plan(health, symbol_info, book):
    """Plan one bounded entry/exit pair; dispatch still reserves the exit atomically."""
    from factorlab.integrations.binance_futures_trading.demo_runtime import MAX_NOTIONAL, MAX_QUANTITY
    zero = dict(mode='ZERO_POST_SWITCH_ONLY', configuration={})
    budget, campaign = health.get('global_budget') or {}, health.get('campaign') or {}
    if (budget.get('state') != 'RUNNING' or budget.get('remaining_posts', 0) < 2
            or campaign.get('remaining_posts', 0) < 2 or not health.get('account_recovered')
            or health.get('unknown_count') != 0
            or health.get('open_orders') != [] or health.get('positions') != []):
        return zero
    funds = health.get('equity')
    if not isinstance(funds, dict):
        return zero
    try:
        values = (funds['walletBalance'], funds['unrealizedProfit'], funds['availableBalance'],
                  health['nav_usdt'], budget['opening_equity'], budget['max_loss'],
                  budget['remaining_notional'])
        if any(isinstance(value, bool) for value in values):
            return zero
        wallet, unrealized, available, reported_nav, opening, max_loss, remaining_notional = map(D, values)
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return zero
    if not all(value.is_finite() for value in (
            wallet, unrealized, available, reported_nav, opening, max_loss, remaining_notional)):
        return zero
    nav = wallet + unrealized
    if (nav != reported_nav or nav <= 0 or available < 0
            or opening <= 0 or max_loss <= 0 or opening - nav >= max_loss):
        return zero
    filters = {row['filterType']: row for row in symbol_info['filters']}
    tick = D(filters['PRICE_FILTER']['tickSize'])
    quantity = D('.04')
    lot = filters['LOT_SIZE']
    if not D(lot['minQty']) <= quantity <= min(D(lot['maxQty']), MAX_QUANTITY):
        return zero
    if quantity % D(lot['stepSize']):
        return zero
    # Both entry and exit prices are capped in the strategy; reserve at the caps.
    cap = (D(book['askPrice']) * D('1.01') / tick).to_integral_value(rounding=ROUND_CEILING) * tick
    notional = quantity * cap
    min_notional = D(filters.get('MIN_NOTIONAL', {}).get('notional', '0'))
    notional_filter = filters.get('NOTIONAL', {})
    if (not D(filters['PRICE_FILTER']['minPrice']) <= cap <= D(filters['PRICE_FILTER']['maxPrice'])
            or notional < max(min_notional, D(notional_filter.get('minNotional', '0')))
            or notional > min(MAX_NOTIONAL, D(notional_filter.get('maxNotional', str(MAX_NOTIONAL))))
            or remaining_notional < notional * 2
            or available < notional):
        return zero
    return dict(mode='ROUNDTRIP_2_POST', configuration=dict(quantity=str(quantity), tick=str(tick),
        max_entry_price=str(cap), max_exit_price=str(cap), exit_budget_notional=str(notional)))


def can_downgrade_after_timeout(health, plan, evidence):
    return (plan['mode'] == 'ZERO_POST_SWITCH_ONLY' and health.get('account_recovered')
            and health.get('unknown_count') == 0 and not health.get('positions')
            and not health.get('open_orders') and D(evidence['actual_filled_quantity']) == 0)


def real_fill_evidence(orders, receipts, entry_id, exit_id, *, inventory):
    """Match protocol order identities to exchange fills, quantities and commissions."""
    from factorlab.trading.contracts import OrderStatus, Side, TERMINAL
    result = dict(verified=False, entry_id=entry_id, exit_id=exit_id)
    entry, exit_order = orders.get(entry_id), orders.get(exit_id)
    result['actual_filled_quantity'] = str(entry.snapshot.cumulative_filled_quantity) if entry else '0'
    if entry is None or exit_order is None:
        return result
    a, b = entry.snapshot, exit_order.snapshot
    if (a.status not in TERMINAL or b.status is not OrderStatus.FILLED
            or a.reconcile_required or b.reconcile_required
            or a.intent.side is not Side.BUY or b.intent.side is not Side.SELL
            or a.intent.reduce_only or not b.intent.reduce_only
            or a.cumulative_filled_quantity <= 0
            or a.cumulative_filled_quantity != b.cumulative_filled_quantity or D(inventory) != 0):
        return result
    fills = {}
    for key, snapshot in ((entry_id, a), (exit_id, b)):
        matching = [row for row in receipts if row['order']['clientOrderId'] == key
                    and row['order']['status'] == snapshot.status.value]
        if not matching:
            return result
        receipt = matching[-1]
        trades = receipt['trades']
        if (str(receipt['order']['orderId']) != str(snapshot.exchange_order_id)
                or receipt['order']['side'] != snapshot.intent.side.value
                or receipt['order']['symbol'] != snapshot.intent.instrument_id
                or D(receipt['order']['executedQty']) != snapshot.cumulative_filled_quantity
                or not trades or len({str(t['id']) for t in trades}) != len(trades)
                or any(str(t['orderId']) != str(receipt['order']['orderId'])
                       or t['symbol'] != receipt['order']['symbol']
                       or 'commission' not in t or t.get('commissionAsset') != 'USDT' for t in trades)
                or sum((D(t['qty']) for t in trades), D(0)) != snapshot.cumulative_filled_quantity
                or sum((D(t['commission']) for t in trades), D(0)) != snapshot.cumulative_fee):
            return result
        fills[key] = dict(quantity=str(snapshot.cumulative_filled_quantity), status=snapshot.status.value,
            trades=trades, commissions=[dict(amount=t['commission'], asset=t['commissionAsset']) for t in trades])
    return dict(result, verified=True, fills=fills, final_inventory=str(inventory))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path,
                        help='new evidence file; existing evidence is never overwritten')
    args = parser.parse_args(argv)
    with args.output.open('x', encoding='utf-8') as stream:
        try:
            result = preflight(DemoCredentialStore())
        except SafetyBlocked as error:
            result = dict(observed_at=datetime.now(timezone.utc), source='LOCAL_ADMISSION',
                          statuses=['BLOCKED_AUTHORIZATION', 'REAL_DEMO_FILL_NOT_VERIFIED'],
                          execution_admission='BLOCKED', reason=str(error), network_writes=0)
        json.dump(result, stream, indent=2, default=str)
        stream.write('\n')
    print(json.dumps(dict(statuses=result['statuses'], execution_admission='BLOCKED')))


if __name__ == '__main__':
    main()
