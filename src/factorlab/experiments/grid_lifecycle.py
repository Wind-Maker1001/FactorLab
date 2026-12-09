"""Predeclared lifecycle diagnosis on the reused hourly Paper sample."""
from collections import deque
import json
from pathlib import Path

import pandas as pd

from factorlab.experiments.grid_empirical import summarize
from factorlab.experiments.grid_paper import D


def lifecycle_metrics(directory):
    directory = Path(directory)
    metrics = summarize(directory)
    nav = pd.read_csv(directory / 'daily.csv')
    trades = pd.read_csv(directory / 'trades.csv')
    result = json.loads((directory / 'result.json').read_text(encoding='utf-8'))
    lots = deque()
    ages = []
    cycles = exit_sells = 0
    end = pd.Timestamp(nav.date.iloc[-1]) + pd.Timedelta(hours=1)
    for trade in trades.itertuples():
        time = pd.Timestamp(trade.event_time)
        quantity = D(trade.executed_shares)
        if trade.side == 'BUY':
            lots.append([quantity, time, False])
        else:
            risk_exit = result['orders'][trade.order_id].get('purpose') == 'RISK_EXIT'
            exit_sells += int(risk_exit)
            while quantity:
                lot = lots[0]
                matched = min(quantity, lot[0])
                ages.append((float(matched), (time-lot[1]).total_seconds()/3600))
                quantity -= matched
                lot[0] -= matched
                lot[2] = lot[2] or risk_exit
                if not lot[0]:
                    lots.popleft()
                    cycles += int(not lot[2])
    for quantity, time, _ in lots:
        ages.append((float(quantity), (end-time).total_seconds()/3600))
    total = sum(q for q, _ in ages)
    triggers = [r for r in result['risk'] if r['kind'] == 'RISK_TRIGGER' and r.get('state') == 'EXITING']
    exit_orders = {key: order for key, order in result['orders'].items() if order.get('purpose') == 'RISK_EXIT'}
    exit_risk = [r for r in result['risk'] if r.get('order_id') in exit_orders]
    return metrics | dict(
        exit_orders_created=len(exit_orders),
        exit_orders_rejected=sum(o['status']=='REJECTED' for o in exit_orders.values()),
        exit_fill_admission_denials=sum(r['kind']=='FILL_ADMISSION_DENIED' for r in exit_risk),
        exit_volume_blocked_bars=sum(r['kind']=='EXIT_NO_EXECUTABLE_VOLUME' for r in exit_risk),
        exit_orders_unfilled=sum(D(o['cumulative_filled_quantity'])==0 for o in exit_orders.values()),
        grid_cycles=cycles, risk_exit_sell_fills=exit_sells,
        position_hours=sum(q*h for q, h in ages),
        inventory_mean_age_hours=sum(q*h for q, h in ages)/total if total else 0,
        inventory_max_age_hours=max((h for _, h in ages), default=0),
        ttl_confirmed_cancellations=sum(e['cause']=='TTL' and e['status']=='CANCELED' for e in result['lifecycle']),
        natural_expirations=0,
        strategy_cancellations=sum(e['cause']!='TTL' and e['status']=='CANCELED' for e in result['lifecycle']),
        expiry_reseeds=int(nav.expiry_reseeds.iloc[-1]),
        range_rebuilds=int(nav.range_rebuilds.iloc[-1]),
        paused_hours=int(nav.state.eq('PAUSED').sum()),
        exiting_hours=int(nav.state.eq('EXITING').sum()),
        exit_triggers=len(triggers),
        exit_success_rate=float(nav.state.eq('EXITED').any())/len(triggers) if triggers else None,
        final_state=nav.state.iloc[-1],
        final_reason=result['final']['state_reason'],
        exposure_status='EXPOSURE_NOT_MATCHED')




