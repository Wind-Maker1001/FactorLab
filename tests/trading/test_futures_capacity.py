"""Thirty-symbol signed decision, margin admission and durable recovery workload."""
from decimal import Decimal as D

from factorlab.trading.portfolio_execution import ExecutionQuote, InstrumentRules, PortfolioExecutor, PortfolioStore
from tests.trading.test_futures_signed_portfolio import engine


def test_thirty_symbol_rebalance_and_restart(tmp_path):
    exchange, store, executor = engine(tmp_path)
    symbols = tuple(f'S{i:02}' for i in range(30))
    quotes = {s: ExecutionQuote(s, D(10), D(10), exchange.now, exchange.now,
                               'session', 'offline') for s in symbols}
    rules = {s: InstrumentRules(D('.01'), D('.01'), time_in_force='GTC') for s in symbols}
    try:
        for turn in range(10):
            direction = 1 if turn % 2 == 0 else -1
            weights = {s: D(direction if i % 2 else -direction) / 40 for i, s in enumerate(symbols)}
            key = executor.create(account_id='demo', strategy_id='alpha', strategy_version='1',
                trading_session='session', rebalance_id=f'capacity-{turn}', weights=weights,
                owned_symbols=symbols, now=exchange.now)
            executor.run_once(key, equity=D(1000), quotes=quotes, rules=rules, now=exchange.now)
            store.close()
            store = PortfolioStore(tmp_path / 'futures.sqlite')
            executor = PortfolioExecutor(exchange, store, quote_currency='USDT', clock=lambda: exchange.now)
            for _ in range(3):
                result = executor.run_once(key, equity=D(1000), quotes=quotes, rules=rules, now=exchange.now)
            assert result.phase == 'COMPLETE'
            assert store.holdings('demo', 'alpha') == {s: weights[s] * 10 for s in symbols}
            assert exchange.read_account().initial_margin == D(15)
            assert exchange.wallet == D(1000)
    finally:
        store.close()
