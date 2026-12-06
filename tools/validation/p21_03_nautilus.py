"""Independent official Nautilus micro-replay with explicit shared spot semantics."""
import argparse
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import json
from pathlib import Path
import tempfile

import nautilus_trader
from nautilus_trader.backtest.engine import BacktestEngine
from nautilus_trader.config import BacktestEngineConfig, LoggingConfig
from nautilus_trader.model.currencies import BTC, USDT
from nautilus_trader.model.data import QuoteTick
from nautilus_trader.model.enums import AccountType, OmsType, OrderSide
from nautilus_trader.model.objects import Money
from nautilus_trader.test_kit.providers import TestInstrumentProvider
from nautilus_trader.trading.strategy import Strategy

from factorlab.trading.contracts import Market, OrderIntent, OrderType, Side
from factorlab.trading.control import RiskLimits, TradingController
from factorlab.trading.paper import Instrument, PaperBroker, Quote
from factorlab.trading.storage import PaperStore

T = datetime(2026, 1, 1, tzinfo=timezone.utc)


class Probe(Strategy):
    def __init__(self, instrument, cancel):
        super().__init__()
        self.instrument = instrument
        self.cancel_probe = cancel
        self.tick = 0
        self.records = []
        self.signals = []
        self.order = None

    def on_start(self):
        self.subscribe_quote_ticks(self.instrument.id)

    def on_quote_tick(self, tick):
        self.tick += 1
        if self.tick == 1:
            self.signals.append(dict(side='BUY', at=tick.ts_event))
            if self.cancel_probe:
                self.order = self.order_factory.limit(self.instrument.id, OrderSide.BUY,
                    self.instrument.make_qty(1), self.instrument.make_price(90))
            else:
                self.order = self.order_factory.market(self.instrument.id, OrderSide.BUY, self.instrument.make_qty(1))
            self.submit_order(self.order)
        elif self.tick == 2:
            if self.cancel_probe:
                self.cancel_order(self.order)
            else:
                self.signals.append(dict(side='SELL', at=tick.ts_event))
                self.submit_order(self.order_factory.market(self.instrument.id, OrderSide.SELL, self.instrument.make_qty(1)))

    def on_order_event(self, event):
        row = dict(kind=type(event).__name__, at=event.ts_event)
        for name in ('last_qty', 'last_px', 'commission'):
            if hasattr(event, name):
                row[name] = str(getattr(event, name))
        self.records.append(row)


def nautilus_case(bid, ask, cancel):
    instrument = TestInstrumentProvider.btcusdt_binance()
    engine = BacktestEngine(BacktestEngineConfig(logging=LoggingConfig(bypass_logging=True)))
    engine.add_venue(instrument.id.venue, OmsType.NETTING, AccountType.CASH,
                     [Money(10000, USDT), Money(0, BTC)], use_message_queue=False)
    engine.add_instrument(instrument)
    ticks = []
    for minute in range(3):
        ns = int((T + timedelta(minutes=minute)).timestamp()) * 10**9
        ticks.append(QuoteTick(instrument.id, instrument.make_price(bid), instrument.make_price(ask),
                               instrument.make_qty(100), instrument.make_qty(100), ns, ns))
    engine.add_data(ticks)
    strategy = Probe(instrument, cancel)
    engine.add_strategy(strategy)
    engine.run()
    account = engine.cache.account_for_venue(instrument.id.venue)
    cash = account.balance_total(USDT).as_decimal()
    base = account.balance_total(BTC).as_decimal()
    result = dict(signals=strategy.signals, events=strategy.records, cash=str(cash), inventory=str(base),
                  terminal_nav=str(cash + base * D(str(bid))),
                  order_statuses=[str(order.status.name) for order in engine.cache.orders()],
                  fee_rate=str(instrument.taker_fee), funding='NOT_APPLICABLE_SPOT')
    engine.dispose()
    return result


def factorlab_case(bid, ask, cancel, rate):
    clock = [T]
    broker = PaperBroker(Market.BINANCE_SPOT, 'isolated-probe', (Instrument('BTCUSDT', 'USDT'),),
                         {'USDT': D(10000)}, fee_rate=D(rate))
    with tempfile.TemporaryDirectory() as root, ExitStack() as cleanup:
        store = PaperStore(Path(root) / 'paper.sqlite')
        cleanup.callback(store.db.close)
        controller = TradingController(broker, store, clock=lambda: clock[0],
            limits=RiskLimits(D(20000), D(20000), D(20000), 100))
        signals = []
        for minute in range(2):
            clock[0] = T + timedelta(minutes=minute)
            side = Side.BUY if minute == 0 else Side.SELL
            controller.quote(Quote('BTCUSDT', D(str(ask if side is Side.BUY else bid)), clock[0]))
            if cancel and minute == 1:
                controller.cancel('probe-0')
                continue
            signals.append(dict(side=side.value, at=int(clock[0].timestamp()) * 10**9))
            controller.submit(OrderIntent(Market.BINANCE_SPOT, 'BTCUSDT', side,
                OrderType.LIMIT if cancel else OrderType.MARKET, D(1), D(90) if cancel else None, f'probe-{minute}'))
            if not cancel:
                controller.fill(f'probe-{minute}', D(1))
        position = broker.state.positions.get('BTCUSDT')
        inventory = D(0) if position is None else position.quantity
        cash = broker.state.cash['USDT']
        result = dict(signals=signals, cash=str(cash), inventory=str(inventory), terminal_nav=str(cash + inventory * D(str(bid))),
                      fees=str(sum(event.cumulative_fee for event in broker.state.confirmations.values() if event.status.value == 'FILLED')),
                      order_statuses=[record.snapshot.status.value for record in broker.state.orders.values()],
                      fills=[dict(at=int(event.event_time.timestamp()) * 10**9, quantity=str(event.cumulative_filled_quantity), price=str(event.fill_price))
                             for event in broker.state.confirmations.values() if event.status.value == 'FILLED'],
                      failure_records=[dict(kind='OrderRejected', client_order_id=identity)
                                       for identity, record in broker.state.orders.items()
                                       if record.snapshot.status.value == 'REJECTED'],
                      funding='NOT_APPLICABLE_SPOT')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    results = []
    for name, bid, ask, cancel in [('flat_roundtrip', 100, 100, False), ('spread_roundtrip', 99, 101, False), ('unfilled_cancel', 99, 101, True)]:
        independent = nautilus_case(bid, ask, cancel)
        native = factorlab_case(bid, ask, cancel, independent['fee_rate'])
        independent['fills'] = [dict(at=e['at'], quantity=str(D(e['last_qty'])), price=str(D(e['last_px'])))
                                 for e in independent['events'] if e['kind'] == 'OrderFilled']
        independent['fees'] = str(sum((D(e['commission'].split()[0]) for e in independent['events'] if e['kind'] == 'OrderFilled'), D(0)))
        independent['failure_records'] = [e for e in independent['events'] if e['kind'] in {'OrderRejected', 'OrderDenied', 'OrderCancelRejected'}]
        differences = {key: dict(nautilus=independent[key], factorlab=native[key]) for key in ('cash', 'inventory', 'terminal_nav', 'fees')
                       if D(independent[key]) != D(native[key])}
        if independent['signals'] != native['signals']:
            differences['signals'] = dict(nautilus=independent['signals'], factorlab=native['signals'])
        if sorted(independent['order_statuses']) != sorted(native['order_statuses']):
            differences['order_statuses'] = dict(nautilus=independent['order_statuses'], factorlab=native['order_statuses'])
        normalized = lambda rows: [(r['at'], D(r['quantity']), D(r['price'])) for r in rows]
        if normalized(independent['fills']) != normalized(native['fills']):
            differences['fills'] = dict(nautilus=independent['fills'], factorlab=native['fills'])
        if independent['failure_records'] or native['failure_records']:
            differences['failure_records'] = dict(nautilus=independent['failure_records'], factorlab=native['failure_records'])
        results.append(dict(name=name, evidence_class='SYNTHETIC', nautilus=independent, factorlab=native, differences=differences))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(dict(upstream_version=nautilus_trader.__version__,
        venue_queue=False, interval_seconds=60, fee_semantics='instrument taker rate',
        price_semantics='side quote, immediate orders, constant one-level quote', cases=results), indent=2) + '\n', encoding='utf-8')
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
