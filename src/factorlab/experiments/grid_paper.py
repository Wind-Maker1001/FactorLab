"""Close-quote research driven exclusively by authoritative Paper transactions."""
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_EVEN
import json
from pathlib import Path

import pandas as pd

from factorlab.dataset.identity import json_hash
from factorlab._identity import source_context_root
from factorlab.experiments.provenance import capture_provenance
from factorlab.evaluation.research import EvaluationContext, ResearchEvaluation, compare_results
from factorlab.strategies.grid import GridConfig
from factorlab.strategies.grid_execution import GridExecution, _project_paper_account, project_paper_account
from factorlab.trading.contracts import FundingEvent, funding_event_id, Market, OrderIntent, OrderType, Side, OrderStatus, Position, ZERO, decimal_value
from factorlab.trading.control import RiskLimits, TradingController, RiskRejected
from factorlab.trading.execution import execution_candidate
from factorlab.trading.paper import Instrument, PaperBroker, Quote, InsufficientCollateral
from factorlab.trading.storage import PaperStore


SCHEMA_VERSION = 1
SYMBOL = 'GRIDUSD'
EVIDENCE = ['SOFTWARE_ONLY', 'SYNTHETIC_QUOTE_EXECUTION', 'NO LIVE MONEY',
            'PIT_UNVERIFIED', 'HFQ_UNVERIFIED', 'FORMAL_ADMISSION_BLOCKED']


def D(value):
    return Decimal(str(value))


def deterministic_bars():
    """Small fixed daily path with oscillation, a gap and ATR warmup."""
    prices = [100, 90, 80, 90, 100, 110, 120, 100, 85, 95, 105, 115]
    return [dict(id=f'bar-{i}', time=str(day.date()), price=price, volume=20,
                 completed_bar=True, high=price + 2, low=price - 2, close=price)
            for i, (day, price) in enumerate(zip(pd.bdate_range('2026-01-01', periods=len(prices)), prices))]


def _write(path, value):
    path.write_text(json.dumps(value, default=str, indent=2, sort_keys=True,
                               allow_nan=False) + '\n', encoding='utf-8')


def _bars(bars, start, end, interval='1d', *, close_only=False):
    frame = pd.DataFrame(bars).copy()
    required = {'id', 'time', 'price', 'close', 'completed_bar'}
    if not close_only:
        required |= {'volume', 'high', 'low'}
    if not required.issubset(frame):
        raise ValueError('completed close observations required' if close_only else 'daily completed OHLC bars required')
    if close_only:
        if {'high', 'low', 'volume'} & set(frame):
            raise ValueError('close-only scenarios must not supply OHLC or volume')
        for row in frame.itertuples():
            price, close = D(row.price), D(row.close)
            decimal_value(price, 'scenario price', positive=True)
            if price != close:
                raise ValueError('scenario price must equal close')
    if interval not in {'1d', '1h'}:
        raise ValueError('interval must be 1d or 1h')
    dates = pd.to_datetime(frame.time)
    if interval == '1h':
        if dates.dt.tz is None or str(dates.dt.tz) != 'UTC':
            raise ValueError('hourly bars require UTC timestamps')
        aligned = dates.eq(dates.dt.floor('h')).all()
    else:
        aligned = dates.dt.tz is None and dates.eq(dates.dt.normalize()).all()
    if (dates.isna().any() or dates.duplicated().any()
            or not dates.is_monotonic_increasing or not aligned):
        raise ValueError('bars require unique ordered aligned timestamps')
    if frame.id.duplicated().any() or not frame.completed_bar.eq(True).all():
        raise ValueError('unique completed bars required')
    if start is not None:
        bound = pd.Timestamp(start)
        if interval == '1h':
            bound = bound.tz_localize('UTC') if bound.tzinfo is None else bound.tz_convert('UTC')
        frame = frame.loc[dates >= bound]
    if end is not None:
        bound = pd.Timestamp(end)
        if interval == '1h':
            bound = bound.tz_localize('UTC') if bound.tzinfo is None else bound.tz_convert('UTC')
        frame = frame.loc[dates <= bound]
    if frame.empty:
        raise ValueError('empty research window')
    return frame.to_dict('records')


def run_experiment(output, *, bars, config, rules, capital, fee_rate, slippage,
                   start=None, end=None, participation=1, fee_estimate=None, no_trade=False,
                   market=Market.BINANCE_EQUITY, instrument_id=SYMBOL, data_identity=None,
                   interval='1d', buy_hold=False, reference_budget=None,
                   account_id='research-grid', max_exit_quantity=None,
                   scenario=None, synthetic_capacity=None, inventory_risk=None,
                   research_wal=False, grid_factory=None, provenance=None,
                   research_execution=None, in_memory_store=False, return_artifacts=False,
                   funding=None):
    """Run one fresh dedicated equity Paper account and save auditable receipts.

    Capital is total starting equity; declared inventory is an endowed position,
    not a fictitious initial fill. Slippage and fee_rate are decimal fractions.
    fee_estimate is solely the Grid reservation schedule, including any minimum
    fee assumption; Paper always charges proportional fee_rate, never minima.
    Orders consume a shared bar-volume budget at close, only on later bars.
    Optional funding requires hourly futures and zero endowed inventory; timestamp,
    rate and mark_price settle carried holdings at their exact UTC instants before
    the next hourly close observation/fills, including funding first at exact ties.
    """
    if grid_factory is not None and (inventory_risk is not None or no_trade or buy_hold):
        raise ValueError('research Grid factory requires a dedicated strategy arm')
    if scenario not in {None, 'CLOSE_ONLY_SCENARIO'}:
        raise ValueError('unknown execution scenario')
    if research_execution is not None and (
            interval != '1h' or scenario is not None or no_trade or buy_hold
            or inventory_risk is not None or grid_factory is not None):
        raise ValueError('research execution clock requires a real hourly Grid arm')
    close_only = scenario == 'CLOSE_ONLY_SCENARIO'
    if close_only:
        if config.mode == 'atr':
            raise ValueError('close-only scenarios cannot supply ATR OHLC')
        synthetic_capacity = D(synthetic_capacity)
        decimal_value(synthetic_capacity, 'synthetic_capacity', positive=True)
    elif synthetic_capacity is not None:
        raise ValueError('synthetic capacity requires CLOSE_ONLY_SCENARIO')
    bars = _bars(bars, start, end, interval, close_only=close_only)
    funding_schedule = []
    if funding is not None:
        if interval != '1h' or market != Market.BINANCE_USDM or no_trade or buy_hold:
            raise ValueError('historical funding requires an hourly futures Grid arm')
        # TODO: support endowed first-open funding once Grid can bind without an observation.
        if config.initial_inventory:
            raise ValueError('historical funding requires zero initial inventory')
        funding = funding.loc[:, ['timestamp', 'rate', 'mark_price']].copy()
        funding['timestamp'] = pd.to_datetime(funding.timestamp, utc=True)
        if (funding.timestamp.isna().any() or funding.timestamp.duplicated().any()
                or not funding.timestamp.is_monotonic_increasing):
            raise ValueError('funding requires unique ordered UTC settlement timestamps')
        bar_times = pd.to_datetime([bar['time'] for bar in bars], utc=True)
        if research_execution is not None:
            raise ValueError('historical funding requires the hourly close execution clock')
        window = funding.loc[funding.timestamp.between(
            bar_times[0], bar_times[-1] + pd.Timedelta(hours=1) - pd.Timedelta(microseconds=1))]
        for row in window.itertuples(index=False):
            rate, mark = D(row.rate), D(row.mark_price)
            if not rate.is_finite():
                raise ValueError('finite funding rate required')
            decimal_value(mark, 'funding mark_price', positive=True)
            funding_schedule.append((row.timestamp, rate, mark))
    capital, fee_rate, slippage, participation = map(D, (capital, fee_rate, slippage, participation))
    decimal_value(capital, 'capital', positive=True)
    decimal_value(fee_rate, 'fee_rate')
    decimal_value(slippage, 'slippage')
    if fee_rate >= 1 or slippage >= 1 or not ZERO <= participation <= 1:
        raise ValueError('fee_rate/slippage must be below one and participation in [0, 1]')
    if reference_budget is not None:
        if not buy_hold or config.initial_inventory:
            raise ValueError('bounded reference requires buy_hold and zero initial inventory')
        reference_budget = {key: D(value) for key, value in reference_budget.items()}
        for key in ('max_inventory', 'max_order'):
            decimal_value(reference_budget[key], key, positive=True)
        if rules.step_size != D('0.01'):
            raise ValueError('bounded reference requires the frozen 0.01 quantity step')
    inventory = D(config.initial_inventory) * rules.quantity_unit
    cash = capital - inventory * D(config.initial_price) if market == Market.BINANCE_EQUITY else capital
    currency = 'USD' if market == Market.BINANCE_EQUITY else 'USDT'
    if cash < 0:
        raise ValueError('capital does not cover endowed inventory')
    config = replace(config, initial_cash=float(cash))
    write_files = not (in_memory_store and return_artifacts)
    if write_files:
        output = Path(output).resolve()
        output.mkdir(parents=True, exist_ok=False)
    bar_delta = timedelta(hours=1) if interval == '1h' else timedelta(days=1)
    close_offset = bar_delta - timedelta(microseconds=1)

    def open_utc(bar):
        raw = bar['time']
        if isinstance(raw, datetime):
            dt = raw
        else:
            dt = datetime.fromisoformat(str(raw).replace('Z', '+00:00'))
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    def close_time(bar):
        return open_utc(bar) + close_offset

    now = [close_time(bars[0])]
    broker = PaperBroker(market, account_id, (Instrument(instrument_id, currency),),
                        {currency: cash}, fee_rate=fee_rate)

    def initialize(state):
        if inventory:
            state.positions[instrument_id] = Position(instrument_id, inventory, D(config.initial_price),
                                                      D(config.initial_price), currency)

    store = (PaperStore(':memory:') if in_memory_store
             else PaperStore(output / 'paper.sqlite', research_wal=research_wal))
    try:
        controller = TradingController(broker, store, clock=lambda: now[0], initialize_state=initialize,
            limits=RiskLimits(capital, capital, capital, 1000))
        grid_type, risk_options = grid_factory or GridExecution, {}
        if inventory_risk is not None:
            from factorlab.experiments.grid_inventory_risk import InventoryRiskGrid
            if interval != '1h' or inventory:
                raise ValueError('inventory risk research requires hourly bars and zero endowment')
            grid_type, risk_options = InventoryRiskGrid, dict(inventory_risk=inventory_risk)
        grid = grid_type(config, rules, **risk_options, deployment_id='research', account_id=account_id,
            market=market, instrument_id=instrument_id, initial_equity=capital,
            fee_rate=fee_rate, fees=fee_estimate, max_exit_quantity=max_exit_quantity)
        rows, trades, risk = [], [], []
        funding_rows = []
        funding_to_date = ZERO
        funding_cursor = 0
        order_details = {}
        lifecycle = []
        last_risk = None
        estimated_total = ZERO
        fees_to_date = ZERO
        ref_turnover = ZERO
        peak = capital

        def working_orders():
            return [(key, record.snapshot) for key, record in broker.state.orders.items()
                    if record.observed_at < now[0] and record.snapshot.status not in
                    {OrderStatus.FILLED, OrderStatus.CANCELED, OrderStatus.REJECTED}]

        def match(orders, price_reference, *, minute=False):
            nonlocal budget, day_fee, day_slippage, day_notional, estimated_total
            for key, order in orders:
                candidate = execution_candidate(order, ask=price_reference, bid=price_reference, budget=budget,
                                                slippage=slippage, step=rules.step_size)
                if research_execution is not None:
                    research_execution.observe_order(now[0], order, price_reference, budget, candidate,
                                                     slippage, rules.step_size)
                if candidate is None:
                    if order_details[key].get('purpose') == 'RISK_EXIT':
                        risk.append(dict(time=bar['time'], kind='EXIT_NO_EXECUTABLE_VOLUME', order_id=key))
                    continue
                quantity, price = candidate
                try:
                    if minute:
                        quote = Quote(instrument_id, price_reference, now[0])
                        feedback = grid.fill_research_quote(
                            controller, key, quantity, price, quote, delivery=grid.delivery + 1)
                        event = None
                        if feedback is not None:
                            event, reverse = feedback
                            reversals.append(reverse)
                    elif buy_hold:
                        event = controller.fill(key, quantity, price)
                    else:
                        event = grid.fill_paper(controller, key, quantity, price, delivery=grid.delivery + 1)
                except InsufficientCollateral:
                    risk.append(dict(time=bar['time'], kind='INSUFFICIENT_COLLATERAL', order_id=key))
                    continue
                if event is None:
                    risk.append(dict(time=bar['time'], kind='FILL_ADMISSION_DENIED', order_id=key))
                    continue
                quantity = event.cumulative_filled_quantity - order.cumulative_filled_quantity
                fee = event.cumulative_fee - order.cumulative_fee
                slip = quantity * abs(price - price_reference)
                if research_execution is not None:
                    research_execution.record_fill(event, price_reference)
                estimate = fee + slip if buy_hold else grid.estimated_cost(order.intent.side, price, quantity)
                estimated_total += estimate
                notional = quantity * price
                trades.append(dict(execution_date=bar['time'], event_time=event.event_time.isoformat(),
                    order_id=key, event_id=event.event_id,
                    cumulative_filled_quantity=str(event.cumulative_filled_quantity),
                    cumulative_fee=str(event.cumulative_fee),
                    side=order.intent.side.value, grid_level=order_details[key]['grid_level'],
                    executed_shares=float(quantity), execution_price=float(price),
                    trade_notional=float(notional), fee=float(fee), slippage=float(slip),
                    transaction_cost=float(fee + slip), estimated_budget_cost=float(estimate)))
                day_fee += fee
                day_slippage += slip
                day_notional += notional
                budget -= quantity

        for bar in bars:
            day_funding = ZERO
            while (funding_cursor < len(funding_schedule)
                   and funding_schedule[funding_cursor][0] <= pd.Timestamp(close_time(bar))):
                settlement, rate, mark = funding_schedule[funding_cursor]
                funding_cursor += 1
                position = broker.state.positions.get(instrument_id)
                quantity = position.quantity if position else ZERO
                amount = (-quantity * mark * rate).quantize(D('0.00000001'), rounding=ROUND_HALF_EVEN)
                day_funding += amount
                if amount:
                    now[0] = settlement.to_pydatetime()
                    tran_id = f'historical-{settlement.value}'
                    event = FundingEvent(account_id=account_id, tran_id=tran_id,
                        symbol=instrument_id, asset=currency, income_type='FUNDING_FEE',
                        amount=amount, event_time=now[0], source='offline-funding-model',
                        event_id=funding_event_id('FUNDING_FEE', tran_id),
                        metadata=dict(mark_price=str(mark), rate=str(rate)))
                    grid.apply_funding_paper(controller, event, delivery=grid.delivery + 1)
                funding_to_date += amount
                funding_rows.append(dict(timestamp=settlement, rate=str(rate), mark_price=str(mark),
                    quantity=str(quantity), amount=str(amount)))
            now[0] = close_time(bar)
            hour_close = now[0]
            close = D(bar['close'])
            budget = synthetic_capacity if close_only else D(bar['volume']) * participation
            day_fee = day_slippage = day_notional = ZERO
            reversals = []
            if research_execution is not None:
                budget = research_execution.capacity
                minutes = research_execution.start_hour(bar, working_orders())
                for minute_time, minute_close in minutes:
                    now[0] = minute_time
                    match(working_orders(), minute_close, minute=True)
                now[0] = hour_close
            prior = working_orders()
            if no_trade or buy_hold:
                controller.quote(Quote(instrument_id, close, now[0]))
            else:
                observation = dict(bar)
                if close_only:
                    observation['scenario'] = scenario
                if interval == '1h':
                    # Grid's observation contract uses timezone-free UTC coordinates.
                    observation['time'] = open_utc(bar).replace(tzinfo=None).isoformat()
                if research_execution is not None:
                    # Grid's volume field is an integer; research capacity is independent.
                    observation['volume'] = int(D(bar['volume']))
                if reversals:
                    grid.observe_research_hour(controller, observation, tuple(reversals),
                                               delivery=grid.delivery + 1, observed_at=now[0])
                else:
                    grid.observe_paper(controller, observation, delivery=grid.delivery + 1, observed_at=now[0])
            match(prior, close)
            if buy_hold and not broker.state.orders:
                limit = (close * (1 + slippage) // rules.tick_size) * rules.tick_size
                if reference_budget is None:
                    quantity = (capital / (limit * (1 + fee_rate)) // rules.step_size) * rules.step_size
                    chunks = [('buy-hold', quantity)]
                else:
                    quantity = (min(reference_budget['max_inventory'],
                        capital / (close * (1 + slippage) * (1 + fee_rate)))
                        // rules.step_size) * rules.step_size
                    maximum = int(reference_budget['max_order'] // rules.step_size)
                    minimum = int(max(rules.min_quantity / rules.step_size,
                        rules.min_notional / (limit * rules.step_size)).to_integral_value(
                            rounding=ROUND_CEILING))
                    units = int(quantity / rules.step_size)
                    if maximum < minimum or units < minimum:
                        raise ValueError('bounded reference quantity cannot meet frozen minimum')
                    count = (units + maximum - 1) // maximum
                    if units < count * minimum:
                        raise ValueError('bounded reference order fails frozen minimum rules')
                    chunks = []
                    remaining = units
                    for index in range(count):
                        chunk = min(maximum, remaining - (count - index - 1) * minimum)
                        chunks.append((f'buy-hold-{index:02d}', chunk * rules.step_size))
                        remaining -= chunk
                for key, chunk in chunks:
                    intent = OrderIntent(market, instrument_id, Side.BUY, OrderType.LIMIT,
                                         chunk, limit, key)
                    order_details[key] = dict(deployment_id='research', grid_level=None,
                                              target_price=str(limit), purpose='REFERENCE')
                    controller.submit(intent)
            if not no_trade and not buy_hold:
                for key in sorted(grid.cancellations):
                    cause = 'TTL' if key in grid.expirations else grid.reason or 'STRATEGY_CANCEL'
                    event = grid.cancel_paper(controller, key, delivery=grid.delivery + 1)
                    lifecycle.append(dict(time=bar['time'], order_id=key, cause=cause,
                                          status=event.status.value if event is not None else 'UNCONFIRMED'))
                if grid.pending_bar is not None:
                    grid.complete_bar_paper(controller, delivery=grid.delivery + 1)
                for key, order in list(grid.orders.items()):
                    if order.status == OrderStatus.NEW:
                        order_details[key] = dict(deployment_id=grid.deployment_id,
                            grid_level=grid.levels[key], target_price=str(grid.targets[key]),
                            purpose='RISK_EXIT' if grid.state == 'EXITING' else 'GRID')
                        try:
                            grid.submit_paper(controller, key, delivery=grid.delivery + 1)
                        except RiskRejected as error:
                            risk.append(dict(time=bar['time'], kind='SUBMISSION_REJECTED',
                                             order_id=key, reason=error.decision.reason))
                            if grid.state == 'PAUSED':
                                break
                current_risk = (grid.state, grid.reason)
                if (grid.reason is not None and grid.state in {'PAUSED', 'EXITING'}
                        and current_risk != last_risk):
                    risk.append(dict(time=bar['time'], kind='RISK_TRIGGER', state=grid.state, reason=grid.reason))
                last_risk = current_risk
            if no_trade or buy_hold:
                ref_turnover += day_notional
                account = _project_paper_account(broker, instrument_id, ref_turnover)
            else:
                account = grid.account
            peak = max(peak, account.equity)
            position = broker.state.positions.get(instrument_id)
            unrealized = (position.quantity * (position.mark_price - position.entry_price)
                          if position else ZERO)
            fees_to_date += day_fee
            rows.append(dict(date=bar['time'], close=float(close),
                state='REFERENCE' if no_trade or buy_hold else grid.state,
                state_reason=None if no_trade or buy_hold else grid.reason,
                expiry_reseeds=grid.expiry_reseeds, range_rebuilds=grid.rebuilds,
                reseed_pending=grid.pending_expiry_reseed is not None,
                unrealized=float(unrealized),
                realized_gross=float(account.equity - capital - unrealized + fees_to_date - funding_to_date),
                **(dict(funding=float(day_funding)) if funding is not None else {}),
                net_exposure=float(account.inventory * close),
                equity=float(account.equity), cash=float(broker.state.cash[currency]),
                inventory=float(account.inventory), committed=float(account.committed),
                available=float(account.available), drawdown=float(1-account.equity/peak),
                transaction_cost=float(day_fee+day_slippage), fee=float(day_fee), slippage=float(day_slippage),
                turnover=float(day_notional/capital), holdings=int(account.inventory != 0)))
        daily = pd.DataFrame(rows)
        benchmark = 1 + float(inventory / capital) * (
            pd.Series([float(D(b['close'])) for b in bars]) - config.initial_price)
        daily['strategy_nav'] = daily.equity / float(capital)
        daily['benchmark_nav'] = benchmark.astype(float)
        for prefix in ('strategy', 'benchmark'):
            daily[prefix+'_return'] = daily[prefix+'_nav'].pct_change().fillna(daily[prefix+'_nav'].iloc[0]-1)
        daily.date = pd.to_datetime(daily.date)
        ledger = pd.DataFrame(trades, columns=['execution_date', 'event_time', 'order_id', 'event_id',
            'cumulative_filled_quantity', 'cumulative_fee', 'side', 'grid_level',
            'executed_shares', 'execution_price', 'trade_notional', 'fee', 'slippage',
            'transaction_cost', 'estimated_budget_cost'])
        for column in ('trade_notional', 'transaction_cost'):
            ledger[column] = ledger[column].astype(float)
        dataset_id = json_hash(bars) if write_files else ''
        if write_files:
            evaluation_daily, evaluation_ledger = daily.copy(), ledger.copy()
            if interval == '1h':
                evaluation_daily.date = evaluation_daily.date.dt.tz_convert('UTC').dt.tz_localize(None).dt.normalize()
                sums = {'transaction_cost', 'fee', 'slippage', 'turnover', 'funding'}
                evaluation_daily = evaluation_daily.groupby('date', as_index=False).agg(
                    {c: 'sum' if c in sums else 'last' for c in daily.columns if c != 'date'})
                for prefix in ('strategy', 'benchmark'):
                    nav = evaluation_daily[prefix + '_nav']
                    evaluation_daily[prefix + '_return'] = nav.pct_change().fillna(nav.iloc[0] - 1)
                evaluation_ledger.execution_date = pd.to_datetime(
                    evaluation_ledger.execution_date, utc=True).dt.tz_localize(None).dt.normalize()
            context = EvaluationContext(dataset_id=dataset_id, universe_id=instrument_id,
                label='not_used', label_id='not_used', benchmark_id='endowment-no-trade',
                calendar=tuple(evaluation_daily.date.dt.strftime('%Y-%m-%d')), holding_days=1,
                periods_per_year=365 if interval == '1h' else 252,
                source_kind='REAL_CANDIDATE' if isinstance(data_identity, dict) else 'SYNTHETIC')
            result = ResearchEvaluation(context).portfolio('no-trade' if no_trade else 'buy-hold' if buy_hold else config.mode,
                                                         evaluation_daily, trades=evaluation_ledger)
        else:
            result = None
        final = dict(schema_version=SCHEMA_VERSION, evidence=EVIDENCE,
            execution=dict(interval=interval, buy_hold=buy_hold, scenario=scenario,
                           synthetic_capacity=str(synthetic_capacity) if close_only else None,
                           price='later-bar close quote', participation=str(participation),
                           slippage=str(slippage), actual_fee_model='proportional', fee_rate=str(fee_rate)),
            config=asdict(config), rules=asdict(rules), capital=str(capital),
            market=market.value, instrument_id=instrument_id,
            funding='NOT_SIMULATED' if funding is None else dict(model='historical-settlement-before-close',
                amount=str(funding_to_date), settlements=funding_rows),
            fee_budget=dict(rules=[asdict(rule) for rule in grid.fees.rules],
                minimum_fees_applied_by_broker=False, estimated_cost=str(estimated_total),
                actual_fees=str(sum((D(t['fee']) for t in trades), ZERO)),
                actual_cost=str(sum((D(t['transaction_cost']) for t in trades), ZERO)),
                estimate_minus_actual=str(estimated_total-sum((D(t['transaction_cost']) for t in trades), ZERO))),
            final=rows[-1], fills=len(trades), lifecycle=lifecycle,
            totals=dict(fees=float(daily.fee.sum()), slippage=float(daily.slippage.sum()),
                transaction_cost=float(daily.transaction_cost.sum()), turnover=float(daily.turnover.sum()),
                max_drawdown=float(daily.drawdown.max()), max_committed=float(daily.committed.max()),
                max_inventory=float(daily.inventory.max()), risk_triggers=len(risk)), risk=risk,
            orders={key: asdict(record.snapshot) | order_details[key]
                    for key, record in broker.state.orders.items()})
        if research_execution is not None:
            final['execution'].update(research_execution.model())
        if write_files:
            if funding is not None:
                pd.DataFrame(funding_rows).to_csv(output / 'funding.csv', index=False)
            daily.to_csv(output / 'daily.csv', index=False)
            ledger.to_csv(output / 'trades.csv', index=False)
            _write(output / 'evaluation.json', result.to_dict())
            if inventory_risk is not None:
                _write(output / 'inventory-risk.json', dict(rule=inventory_risk, events=grid.risk_events))
            _write(output / 'result.json', final)
            _write(output / 'manifest.json', dict(schema_version=SCHEMA_VERSION,
                dataset_id=dataset_id, data_identity=data_identity,
                window=dict(start=bars[0]['time'], end=bars[-1]['time'], bars=len(bars)),
                provenance=(capture_provenance(source_context_root()) if provenance is None else provenance),
                deterministic=True,
                config=asdict(config), rules=asdict(rules), capital=capital, fee_rate=fee_rate,
                slippage=slippage, participation=participation, no_trade=no_trade,
                interval=interval, buy_hold=buy_hold, scenario=scenario,
                synthetic_capacity=synthetic_capacity,
                account_id=account_id, reference_budget=reference_budget,
                max_exit_quantity=max_exit_quantity,
                **({'inventory_risk': inventory_risk} if inventory_risk is not None else {}),
                **({'research_grid': grid.deployment()} if grid_factory is not None else {}),
                **({'research_execution': research_execution.model()} if research_execution is not None else {}),
                market=market.value, instrument_id=instrument_id,
                fee_estimate=[asdict(rule) for rule in grid.fees.rules]))
        if return_artifacts:
            order_events = [ev for _, ev in store.order_events()]
            fill_events = [ev for ev in order_events if ev.fill_price is not None]
            funding_events_all = [ev for _, ev in store.funding_events()] if hasattr(store, 'funding_events') else []
            artifacts = {
                'daily': daily,
                'rows': rows,
                'trades': trades,
                'ledger': ledger,
                'result': final,
                'order_events': order_events,
                'fill_events': fill_events,
                'funding_events': funding_events_all,
                **({'funding_ledger': pd.DataFrame(funding_rows, columns=[
                    'timestamp', 'rate', 'mark_price', 'quantity', 'amount'])} if funding is not None else {}),
                'state': store.load(),
            }
            return result, artifacts
        return result
    finally:
        store.db.close()


def run_comparison(output, *, bars, config, **kwargs):
    """Evaluate four arms with the identical window, endowment and Paper fees."""
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    bars = list(bars)
    results = [run_experiment(output / 'no-trade', bars=bars, config=config, no_trade=True, **kwargs)]
    for mode in ('arithmetic', 'geometric', 'atr'):
        results.append(run_experiment(output / mode, bars=bars, config=replace(config, mode=mode), **kwargs))
    compare_results(results).to_csv(output / 'comparison.csv', index=False)
    return results


def partition_control_orders(quantity, limit, *, step, minimum_notional, maximum_order):
    """Partition without leaving an illegal sub-minimum final order."""
    step = D(step)
    minimum = max(step, (D(minimum_notional) / limit / step).to_integral_value(rounding='ROUND_CEILING') * step)
    if not quantity:
        return []
    count = int((quantity / D(maximum_order)).to_integral_value(rounding='ROUND_CEILING'))
    if quantity < count * minimum:
        raise ValueError('target cannot be partitioned into legal minimum-notional orders')
    result = []
    for remaining_orders in range(count - 1, -1, -1):
        part = min(D(maximum_order), quantity - remaining_orders * minimum)
        result.append(part)
        quantity -= part
    return result



def simulate_passive_control(bars, *, capital, step, minimum_notional, maximum_order, maximum_inventory, participation, fee_bps, slip_bps, quantity=None, targets=None):
    """Persistent initial LIMITs or one-hour cancel/replace lagged target LIMITs.

    Dynamic targets are grid-dependent, not independent buy-and-hold signals.
    No order generated at a close can trade at that same close. USDM equity is
    represented by a fully collateralized cash-equivalent ledger, with committed
    capital measured as entry basis plus outstanding buy reservations.
    """
    from types import SimpleNamespace
    from factorlab.trading.execution import execution_candidate
    from factorlab.trading.contracts import OrderType, Side
    capital, step = D(capital), D(step)
    def floor_step(value):
        return value // step * step
    fee, slip = D(fee_bps)/10000, D(slip_bps)/10000
    cash, position, basis = capital, D(0), D(0)
    orders, rows, fills = [], [], []
    for i, bar in enumerate(bars):
        close = D(bar['close'])
        budget = D(int(D(bar['volume']))) * D(participation)
        active = []
        for order in orders:
            candidate = execution_candidate(order, ask=close, bid=close, budget=budget,
                                            slippage=slip, step=step)
            if candidate:
                q, price = candidate
                if order.intent.side == Side.BUY:
                    # Full collateral budget, including already filled entry basis.
                    q = min(q, floor_step(max(D(0), capital-basis)/(price*(1+fee))),
                            floor_step(max(D(0), cash)/(price*(1+fee))))
                if q:
                    cost = q*price*fee
                    if order.intent.side == Side.BUY:
                        cash -= q*price + cost
                        basis += q*price
                        position += q
                    else:
                        basis -= basis*q/position
                        position -= q
                        cash += q*price-cost
                    budget -= q
                    order.cumulative_filled_quantity += q
                    fills.append(dict(execution_date=bar['time'], side=order.intent.side.value,
                        executed_shares=float(q), execution_price=float(price), fee=float(cost),
                        slippage=float(q*abs(price-close)), trade_notional=float(q*price),
                        transaction_cost=float(cost+q*abs(price-close))))
            if order.cumulative_filled_quantity < order.intent.quantity:
                active.append(order)
        orders = active if quantity is not None else []
        if i == 0 and quantity is not None or targets is not None:
            target = D(quantity) if quantity is not None else D(targets[i])
            target = floor_step(min(D(maximum_inventory), target, capital/(close*(1+slip)*(1+fee))))
            delta = target-position
            side = Side.BUY if delta >= 0 else Side.SELL
            limit = (close*(1+slip) // step * step if side == Side.BUY else
                     (close*(1-slip)/step).to_integral_value(rounding='ROUND_CEILING')*step)
            try:
                parts = partition_control_orders(abs(delta), limit, step=step, minimum_notional=minimum_notional, maximum_order=maximum_order)
            except ValueError:
                if quantity is not None:
                    raise
                # A lagged target may require an untradeable dust adjustment.
                parts = []
            for q in parts:
                orders.append(SimpleNamespace(intent=SimpleNamespace(side=side,
                    order_type=OrderType.LIMIT, limit_price=limit, quantity=q),
                    cumulative_filled_quantity=D(0)))
        reserved = sum(((o.intent.quantity-o.cumulative_filled_quantity)*o.intent.limit_price*(1+fee)
                        for o in orders if o.intent.side == Side.BUY), D(0))
        rows.append(dict(date=bar['time'], close=float(close), inventory=float(position),
            equity=float(cash+position*close), net_exposure=float(position*close),
            committed=float(basis+reserved), cash=float(cash)))
    columns = ['execution_date', 'side', 'executed_shares', 'execution_price', 'fee',
               'slippage', 'trade_notional', 'transaction_cost']
    return pd.DataFrame(rows), pd.DataFrame(fills, columns=columns)



def passive_control_stats(nav, fills, *, capital, annualization_periods):
    import numpy as np
    capital = float(capital)
    equity = np.r_[capital, nav.equity.to_numpy()]
    returns = np.diff(equity)/equity[:-1]
    vol = float(np.std(returns, ddof=1))
    down = float(np.sqrt(np.mean(np.minimum(returns, 0)**2)))
    pnl = float(equity[-1]-capital)
    return dict(net_pnl=pnl, net_return=pnl/capital,
        max_drawdown=float(np.max(1-equity/np.maximum.accumulate(equity))),
        mean_notional=float(nav.net_exposure.mean()), max_notional=float(nav.net_exposure.max()),
        max_committed=float(nav.committed.max()), holding_fraction=float(nav.inventory.ne(0).mean()),
        fills=len(fills), turnover_usdt=float(fills.trade_notional.sum()),
        turnover_initial_capital=float(fills.trade_notional.sum()/capital),
        fees=float(fills.fee.sum()), slippage=float(fills.slippage.sum()),
        total_cost=float(fills.transaction_cost.sum()), hourly_volatility=vol,
        annualized_volatility=vol*np.sqrt(annualization_periods), downside_hourly=down,
        sharpe=float(np.mean(returns)/vol*np.sqrt(annualization_periods)) if vol else None,
        sortino=float(np.mean(returns)/down*np.sqrt(annualization_periods)) if down else None)

