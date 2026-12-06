"""Prefunded, independent-account carry scenarios over immutable public observations."""
from decimal import Decimal
from time import perf_counter

import pandas as pd

from factorlab.research.multi_mechanism_execution import replay
from factorlab.trading.contracts import Side
from factorlab.trading.portfolio_accounting import OwnedPosition, account_fill
from .attribution import reconcile_nav, decompose_price, decompose_fx

D = Decimal
ZERO = D(0)
YEAR_SECONDS = D(365 * 86400)


def _d(value):
    return D(str(value))


def _funding_inputs(data):
    """Prior completed candle is an explicit proxy, never a historical mark."""
    bars = data.bars.sort_values('open_time')
    closes = pd.DatetimeIndex(bars.open_time) + pd.Timedelta(hours=1)
    records = []
    for event in data.funding.sort_values('funding_time').itertuples():
        index = closes.searchsorted(event.funding_time, side='right') - 1
        observed = pd.notna(event.mark_price)
        price = event.mark_price if observed else bars.iloc[index]['close'] if index >= 0 else bars.iloc[0]['open']
        records.append(dict(timestamp=event.funding_time, rate=event.funding_rate, mark=price,
                            price_evidence='OBSERVED_SETTLEMENT_MARK' if observed else
                            'PRIOR_COMPLETED_BAR_PROXY' if index >= 0 else 'INCEPTION_OPEN_FLAT_PROXY'))
    return pd.DataFrame(records, columns=['timestamp', 'rate', 'mark', 'price_evidence'])


def _leg(data, scenario, direction, quantity, capital):
    symbol = data.contract.instrument_id
    bars = data.bars.sort_values('open_time').set_index('open_time')
    start, end = bars.index[1], bars.index[-1]
    funding = _funding_inputs(data)
    # These are scenario constraints, not assertions of historical exchange rules.
    step = _d(scenario['base_lot'])
    tick = _d(scenario['price_tick'])
    target = quantity * direction
    weight = target * _d(bars.iloc[1]['open']) / capital
    weights = pd.DataFrame({symbol: [float(weight)]}, index=[bars.index[0]])
    result = replay({symbol: bars}, weights,
        {symbol: funding[['timestamp', 'rate', 'mark']]},
        {symbol: dict(stepSize=str(step), minQty=str(step), minNotional='0', tickSize=str(tick))},
        start, end, capital=float(capital), fee_rate=float(scenario['fee_rate']),
        slippage_bps=float(scenario['impact_bps']), participation=1., allow_short=True,
        output_level='full', liquidate_terminal=False)
    fills = result['fills'].sort_values('timestamp', kind='stable')
    fill_events = list(fills.itertuples())
    owned, realized = OwnedPosition(ZERO, ZERO), ZERO
    for fill in fills.itertuples():
        size, price = _d(fill.quantity), _d(fill.price)
        owned, pnl = account_fill(owned, Side(fill.side), size, size * price, ZERO, fees_in_basis=False)
        realized += pnl
    actual_price_pnl = realized + owned.quantity * _d(bars.iloc[-1]['close']) - owned.cost_basis
    impact = sum((_d(v) for v in fills.slippage_usdt), ZERO)
    fees = sum((_d(v) for v in fills.fee), ZERO)
    cashflows, funding_total = [], ZERO
    terminal_time = end + pd.Timedelta(hours=1)
    for event in funding.itertuples():
        if event.timestamp > terminal_time or event.timestamp < bars.index[0]:
            cashflows.append(dict(time=event.timestamp.isoformat(), rate=str(event.rate),
                base_position=None, valuation_price=str(event.mark), amount=None,
                currency=data.contract.settle_asset, price_evidence=event.price_evidence,
                cashflow_evidence='OUTSIDE_DECLARED_ACCOUNT_WINDOW'))
            continue
        held = ZERO
        # The existing replay settles before fills at the same timestamp.
        for fill in fill_events:
            if fill.timestamp < event.timestamp:
                held += _d(fill.quantity) * (1 if fill.side == 'BUY' else -1)
        amount = -held * _d(event.mark) * _d(event.rate)
        funding_total += amount
        cashflows.append(dict(time=event.timestamp.isoformat(), rate=str(event.rate),
            base_position=str(held), valuation_price=str(event.mark), amount=str(amount),
            currency=data.contract.settle_asset, price_evidence=event.price_evidence,
            cashflow_evidence='CALCULATED_SCENARIO_NOT_CONFIRMED_ACCOUNT_PAYMENT'))
    replay_funding = _d(result['metrics']['funding'])
    funding_residual = replay_funding - funding_total
    nav = _d(result['terminal']['equity'])
    nav_residual = reconcile_nav(capital, nav, external_flow=ZERO,
        components={'price': actual_price_pnl, 'funding': funding_total, 'fees': -fees}).residual
    # Integrate observed open-price notionals over actual elapsed holding intervals.
    financing = borrow = interest = held = ZERO
    fill_index = 0
    financing_apr, borrow_apr, interest_apr = (_d(scenario[key]) for key in
        ('financing_apr', 'borrow_apr', 'cash_interest_apr'))
    prices = bars['open'].tolist()
    for i in range(1, len(bars)):
        left = bars.index[i]
        right = bars.index[i + 1] if i + 1 < len(bars) else terminal_time
        while fill_index < len(fill_events) and fill_events[fill_index].timestamp <= left:
            fill = fill_events[fill_index]
            held += _d(fill.quantity) * (1 if fill.side == 'BUY' else -1)
            fill_index += 1
        elapsed = _d((right - left).total_seconds()) / YEAR_SECONDS
        notional = abs(held) * _d(prices[i])
        financing += notional * financing_apr * elapsed
        borrow += (notional if held < 0 else ZERO) * borrow_apr * elapsed
        interest += capital * interest_apr * elapsed
    adjusted = nav - financing - borrow + interest
    daily = [dict(time=(t + (bars.index[1] - bars.index[0])).isoformat(),
                  equity=str(row.equity), funding=str(row.funding), fees=str(row.fees))
             for t, row in result['daily'].iterrows()]
    return dict(venue=data.contract.venue, symbol=symbol, currency=data.contract.settle_asset,
        initial_capital=str(capital), requested_base=str(target), residual_base=str(owned.quantity),
        native_quantity_unit='contracts' if data.contract.venue == 'gate' else 'base',
        native_quantity_using_published_multiplier=str(owned.quantity / _d(data.contract.contract_size)),
        published_multiplier=data.contract.contract_size, historical_multiplier_verified=False,
        first_fill=None if fills.empty else fills.iloc[0].timestamp.isoformat(),
        entry_price=None if fills.empty else str(fills.iloc[0].price),
        end_price=str(bars.iloc[-1]['close']), account_nav=str(nav),
        scenario_economic_nav=str(adjusted), price_pnl=str(actual_price_pnl),
        reference_price_pnl=str(actual_price_pnl + impact), impact_embedded_in_price=str(impact),
        fees=str(fees), funding=str(funding_total),
        funding_coverage='OBSERVED_EVENTS_ONLY;UNOBSERVED_CASHFLOWS_UNKNOWN',
        historical_actual_funding=None, historical_actual_net_return=None,
        financing_cost=str(financing),
        borrow_cost=str(borrow), interest_income=str(interest),
        nav_residual=str(nav_residual), funding_residual=str(funding_residual),
        funding_events=cashflows, daily_account=daily,
        capital_policy='EXISTING_UNLEVERED_ENTRY_COLLATERAL;NOT_VENUE_MARGIN_RULES',
        terminal_account=dict(result['terminal'], timestamp=result['terminal']['timestamp'].isoformat()),
        risk=dict(maximum_drawdown=result['summary']['maximum_drawdown'],
                  maximum_gross=result['summary']['max_gross'], status=result['summary']['status']))


def run_study(venues, definition):
    """No cross-account transfers, implicit FX, or exchange execution claims."""
    started = perf_counter()
    if len(venues) != 2:
        raise ValueError('carry comparison requires exactly two independently endowed venues')
    if any((data.contract.venue, data.contract.instrument_id, data.version) !=
           (binding['venue'], binding['symbol'], binding['version'])
           for data, binding in zip(venues, definition['venues'])):
        raise ValueError('loaded venues differ from declared ordered economic identities')
    contracts = [v.contract for v in venues]
    if len({c.venue for c in contracts}) != 2 or len({c.base_asset for c in contracts}) != 1:
        raise ValueError('different venues and an explicit common underlying required')
    if any(not c.linear or c.settle_asset != 'USDT' or c.quote_asset != 'USDT' for c in contracts):
        raise ValueError('existing account replay supports linear USDT economics only')
    grids = [pd.DatetimeIndex(v.bars.open_time) for v in venues]
    if (not grids[0].equals(grids[1]) or len(grids[0]) < 3
            or any(delta != pd.Timedelta(hours=1) for delta in grids[0][1:] - grids[0][:-1])
            or any(t != t.floor('h') for t in grids[0])):
        raise ValueError('declare a common complete hourly price window')
    common = sorted(set(venues[0].funding.funding_time) & set(venues[1].funding.funding_time))
    cases = []
    for scenario in definition['scenarios']:
        for directions in definition['directions']:
            legs = [_leg(v, scenario, _d(direction), _d(definition['base_quantity']) *
                         _d(scenario['exposure_multiplier']), _d(definition['capital_per_venue']))
                    for v, direction in zip(venues, directions)]
            total = sum((_d(leg['scenario_economic_nav']) for leg in legs), ZERO)
            initial = _d(definition['capital_per_venue']) * 2
            fx = scenario['report_fx']
            reported = None if fx is None else str(total * _d(fx['end']))
            fx_parts = None if fx is None else decompose_fx(initial, total, _d(fx['start']), _d(fx['end']))
            fx_pnl = None if fx_parts is None else str(fx_parts.fx)
            asset_pnl = None if fx_parts is None else str(fx_parts.local + fx_parts.cross)
            # Gate is an observable reference, not a spot/index-price substitute.
            reference_change = _d(venues[0].bars.iloc[-1]['close']) - _d(venues[0].bars.iloc[1]['open'])
            reference = sum((_d(leg['residual_base']) * reference_change for leg in legs), ZERO)
            actual = sum((_d(leg['reference_price_pnl']) for leg in legs), ZERO)
            price_parts = decompose_price(actual, reference)
            cases.append(dict(scenario=scenario['id'], directions=directions, legs=legs,
                native_currency='USDT', initial_capital=str(initial), final_economic_nav=str(total),
                return_fraction=str(total / initial - 1),
                price_decomposition=dict(total_reference_price_pnl=str(actual),
                    common_underlying_reference=str(reference),
                    cross_venue_spread_change_and_entry_rounding=str(price_parts.basis),
                    reference='FIRST_VENUE_PERPETUAL;NOT_SPOT_OR_INDEX',
                    spot_perpetual_basis=None),
                report_currency=definition['report_currency'], report_value=reported,
                report_asset_pnl=asset_pnl, report_fx_pnl=fx_pnl,
                fx_evidence='UNKNOWN' if fx is None else 'EXPLICIT_SENSITIVITY_NOT_HISTORICAL_FX',
                transfer_assumption='NONE;INDEPENDENT_PREFUNDING', qualification='DATA_LIMITED'))
    return dict(schema_version=1, qualification='DATA_LIMITED',
        estimand='PREFUNDED_FIXED_EXPOSURE_PRICE_AND_OBSERVED_FUNDING_SCENARIOS',
        observed_window=dict(start=grids[0][0].isoformat(),
            end_exclusive=(grids[0][-1] + pd.Timedelta(hours=1)).isoformat()),
        holding_window=dict(start=grids[0][1].isoformat(),
            end=(grids[0][-1] + pd.Timedelta(hours=1)).isoformat()),
        sources=[dict(venue=v.contract.venue, version=v.version,
            bars=len(v.bars), funding_events=len(v.funding), qualification=v.qualification)
                 for v in venues],
        shared_funding_times=len(common), cases=cases,
        missing_evidence=['HISTORICAL_RULES', 'SETTLEMENT_MARKS', 'ACTUAL_FEES_AND_FINANCING',
                          'HISTORICAL_FX', 'EXECUTABLE_LIQUIDITY', 'HISTORICAL_PUBLICATION_TIME'],
        elapsed_seconds=perf_counter() - started)
