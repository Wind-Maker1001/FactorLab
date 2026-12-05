from decimal import Decimal as D
from types import SimpleNamespace as NS

from factorlab.integrations.binance_futures_trading import demo_grid_context as module


def test_lifecycle_registers_symbol_before_reading_exit_book(monkeypatch):
    symbol = 'DOGEUSDT'
    collections = {}
    book = {'bidPrice': '0.05', 'askPrice': '0.051'}

    def require(symbols):
        for key in symbols:
            collections[key] = book

    filters = {
        'LOT_SIZE': {'stepSize': '1', 'minQty': '1', 'maxQty': '100000'},
        'PRICE_FILTER': {'tickSize': '0.00001'},
        'MIN_NOTIONAL': {'notional': '5'},
    }
    risk = NS(capital=NS(strategy_id='instance', reserved=D(0), cash=D(10), capital=D(10)),
              complete=True, positions=(), nav=D(10))
    store = NS(holdings=lambda *args: {}, db=NS(execute=lambda *args: []))
    executor = NS(store=store, capital_policy=NS(risk_snapshot=lambda *args, **kwargs:
        NS(reconciled=True, strategies=[risk])))
    sources = NS(require=require, book=lambda key: collections[key])
    facts = NS(observed_at=0, read_started_monotonic=0,
        usdt=lambda: {'walletBalance': D(10), 'unrealizedProfit': D(0)})
    session = NS(adapter=NS(read_facts=lambda **kwargs: facts, clock=lambda: 0,
        _require_fresh_account_read=lambda *args: None),
        symbol_context=lambda key: NS(rules=NS(filters=filters)),
        _fresh_book=lambda payload, **kwargs: payload,
        controller=NS(limits=NS(max_order_notional=D(7))))
    host = NS(owner=NS(execution=NS(executor=executor, store=store), market_sources=sources),
              session=session)
    runtime = NS(store=NS(binding=lambda: {'account_id': 'account',
        'instance_id': 'instance', 'allocation_id': 'allocation'}), package_id='package',
        strategy=NS(spec=NS(symbols=(symbol,)), binding={'configuration': {'lifecycle': 'F11_F08'}}))
    monkeypatch.setattr(module, 'native_orders', lambda *args: {})
    result = module.grid_context(host, runtime)
    assert result['grid_exits'][symbol]['book'] == book
    assert result['grid_exits'][symbol]['max_notional'] == D(7)
