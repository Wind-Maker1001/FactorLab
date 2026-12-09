"""Independent signed inventory, cash and funding reconstruction from raw fills."""
from decimal import Decimal

import pandas as pd

from factorlab.trading.fifo import fifo_control


def audit_replay(result, funding, *, capital, start, end, tolerance=1e-6,
                 adverse_hourly_rate_shift=0., spot_symbols=(), spot_capital=None):
    """Funding precedes equal-time fills; no PaperBroker accounting is called."""
    def decimal(value):
        return Decimal(str(value))
    cash = decimal(capital)
    spot_symbols = frozenset(spot_symbols)
    wallets = ({'spot': decimal(spot_capital), 'perpetual': decimal(capital)-decimal(spot_capital)}
               if spot_symbols else {})
    quantities, entries = {}, {}
    total_fees, total_funding = Decimal(0), Decimal(0)
    sides = {side: dict(realized=Decimal(0), fees=Decimal(0), funding=Decimal(0))
             for side in ('long', 'short')}
    events = []
    for symbol, frame in funding.items():
        previous = None
        for row in frame.sort_values('timestamp').to_dict('records'):
            time = pd.Timestamp(row['timestamp'])
            if pd.Timestamp(start) <= time <= pd.Timestamp(end):
                row['settlement_hours'] = (time-previous).total_seconds()/3600 if previous is not None else None
                events.append((time, 0, symbol, row))
            previous = time
    for offset, row in enumerate(result['fills'].to_dict('records')):
        events.append((pd.Timestamp(row['timestamp']), 1, offset, row))
    events.sort(key=lambda event: (event[0], event[1], event[2]))
    for _, event_type, identity, row in events:
        if event_type == 0:
            held = quantities.get(identity, Decimal(0))
            if held and adverse_hourly_rate_shift and row['settlement_hours'] is None:
                raise ValueError(f'adverse audit requires preceding settlement for held asset: {identity}')
            amount = -held*decimal(row['mark'])*decimal(row['rate'])
            if held and adverse_hourly_rate_shift:
                amount -= (abs(held)*decimal(row['mark'])*decimal(row['settlement_hours'])
                           *decimal(adverse_hourly_rate_shift))
            total_funding += amount
            if held:
                sides['long' if held > 0 else 'short']['funding'] += amount
            cash += amount
            if wallets:
                wallets['perpetual'] += amount
            continue
        symbol = row['symbol']
        change = decimal(row['quantity'])*(1 if row['side'] == 'BUY' else -1)
        price, fee = decimal(row['price']), decimal(row['fee'])
        held = quantities.get(symbol, Decimal(0))
        entry = entries.get(symbol, Decimal(0))
        closing = min(abs(held), abs(change)) if held*change < 0 else Decimal(0)
        realized = closing*(price-entry)*(1 if held > 0 else -1)
        closing_fee = fee*closing/abs(change)
        if closing:
            side = sides['long' if held > 0 else 'short']
            side['realized'] += realized
            side['fees'] += closing_fee
        opening = abs(change)-closing
        if opening:
            sides['long' if change > 0 else 'short']['fees'] += fee-closing_fee
        remainder = held+change
        if held*change >= 0:
            entries[symbol] = (abs(held)*entry+abs(change)*price)/abs(remainder)
        elif abs(change) > abs(held):
            entries[symbol] = price
        quantities[symbol] = remainder
        cash_change = -change*price-fee if symbol in spot_symbols else realized-fee
        cash += cash_change
        if wallets:
            wallets['spot' if symbol in spot_symbols else 'perpetual'] += cash_change
        total_fees += fee
    terminal = result['terminal']
    residuals = {s: float(q) for s, q in quantities.items() if q}
    cash_error = abs(float(cash)-terminal['cash'])
    fee_error = abs(float(total_fees)-result['metrics']['fees'])
    funding_error = abs(float(total_funding)-result['metrics']['funding'])
    collateral = sum((abs(q)*entries[s] for s, q in quantities.items()
                      if s not in spot_symbols), Decimal(0))
    collateral_error = abs(float(collateral)-terminal['entry_collateral'])
    available_error = abs(float(cash-collateral)-terminal['available'])
    errors = dict(cash=cash_error, fees=fee_error, funding=funding_error,
                  entry_collateral=collateral_error, available=available_error)
    for name, balance in wallets.items():
        recorded = terminal['wallets'][name]
        reserved = collateral if name == 'perpetual' else Decimal(0)
        errors[name+'_cash'] = abs(float(balance)-recorded['cash'])
        errors[name+'_entry_collateral'] = abs(float(reserved)-recorded['entry_collateral'])
        errors[name+'_available'] = abs(float(balance-reserved)-recorded['available'])
    # Flat terminal portfolios also have an independent FIFO NAV identity.
    if not residuals:
        fifo_pnl = 0.
        for _, fills in result['fills'].groupby('symbol', sort=False):
            control = fifo_control(fills.rename(columns={'quantity': 'executed_shares',
                'price': 'execution_price'}), 0, allow_short=True)
            fifo_pnl += control['sold_fifo_net']+control['residual_net']
        fifo_nav = float(capital)+fifo_pnl+float(total_funding)
        errors['fifo_nav'] = abs(fifo_nav-terminal['equity'])
    return dict(passed=all(error <= tolerance for error in errors.values())
                and residuals == result['residuals'], errors_usdt=errors,
                reconstructed_cash=float(cash), reconstructed_funding=float(total_funding),
                side_attribution={name: {**{key: float(value) for key, value in values.items()},
                    'realized_net': float(values['realized']-values['fees']+values['funding'])}
                    for name, values in sides.items()},
                residuals=residuals, tolerance_usdt=tolerance)


def audit_capture(capture, task, funding, definition):
    """Independently reconstruct a saved replay, separate from worker execution."""
    import json
    from pathlib import Path
    from factorlab.research.automatic import write_json
    capture = Path(capture)
    terminal = json.loads((capture/'terminal.json').read_text(encoding='utf-8'))
    summary = json.loads((capture/'summary.json').read_text(encoding='utf-8'))
    from decimal import Decimal
    fills = pd.read_csv(capture/'fills.csv')
    quantities = {}
    for row in fills.to_dict('records'):
        quantities[row['symbol']] = quantities.get(row['symbol'], Decimal(0)) + (
            Decimal(str(row['quantity'])) * (1 if row['side'] == 'BUY' else -1))
    result = dict(fills=fills, terminal=terminal, metrics=summary,
        residuals={s: float(q) for s, q in quantities.items() if q})
    audit = audit_replay(result, funding,
        capital=definition['contract']['portfolio']['initial_capital_usdt'],
        start=pd.Timestamp(task['window'][0]), end=pd.Timestamp(task['window'][1]),
        tolerance=1e-6, adverse_hourly_rate_shift=task['case'].get('adverse_hourly_rate_shift', 0.),
        spot_symbols=definition['contract']['portfolio'].get('spot_symbols', ()),
        spot_capital=definition['contract']['portfolio'].get('spot_initial_capital_usdt'))
    write_json(capture/'independent-audit.json', audit)
    if not audit['passed']:
        raise ValueError(f'independent replay audit failed: {capture}')
    return audit

