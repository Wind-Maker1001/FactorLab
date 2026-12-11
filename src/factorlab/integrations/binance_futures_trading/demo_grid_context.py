"""Per-instance native grid projections from the shared capital authority."""
from decimal import Decimal as D
import json

from factorlab.trading import Market
from factorlab.trading.storage import decode
from .protocol import SafetyBlocked


def native_orders(store, binding, package_id):
    from factorlab.trading.storage import dumps

    with store.transaction():
        store.db.execute('CREATE TABLE IF NOT EXISTS demo_native_order_projection ('
            'binding TEXT NOT NULL, package_id TEXT NOT NULL, native_id TEXT NOT NULL, '
            'client_id TEXT NOT NULL, PRIMARY KEY(binding,package_id,native_id))')
        store.db.execute('CREATE TABLE IF NOT EXISTS demo_native_order_cursor ('
            'id INTEGER PRIMARY KEY CHECK(id=1), position INTEGER NOT NULL)')
        store.db.execute('INSERT OR IGNORE INTO demo_native_order_cursor VALUES(1,0)')
        position, = store.db.execute(
            'SELECT position FROM demo_native_order_cursor WHERE id=1').fetchone()
        rows = store.db.execute('SELECT rowid,payload FROM demo_instance_outbox '
                                'WHERE rowid>? ORDER BY rowid', (position,))
        for position, raw in rows:
            accepted = decode(json.loads(raw))
            receipt = accepted['receipt']
            if receipt['decision']['kind'] != 'orders':
                continue
            identity = dumps(dict(sorted(receipt['binding'].items())))
            for offered, intent in zip(receipt['decision']['orders'], accepted['intents'], strict=True):
                key = identity, receipt['package_id'], offered.client_order_id
                saved = store.db.execute('SELECT client_id FROM demo_native_order_projection '
                    'WHERE binding=? AND package_id=? AND native_id=?', key).fetchone()
                if saved is not None and saved[0] != intent.client_order_id:
                    raise SafetyBlocked('native order identity maps to multiple account orders')
                store.db.execute('INSERT OR IGNORE INTO demo_native_order_projection '
                    'VALUES(?,?,?,?)', (*key, intent.client_order_id))
        store.db.execute('UPDATE demo_native_order_cursor SET position=? WHERE id=1', (position,))
        return dict(store.db.execute('SELECT native_id,client_id FROM demo_native_order_projection '
            'WHERE binding=? AND package_id=?', (dumps(dict(sorted(binding.items()))), package_id)))

def grid_context(host, runtime):
    binding = runtime.store.binding()
    executor = host.owner.execution.executor
    adapter = host.session.adapter
    facts = adapter.read_facts(sync_funding=True)
    funds = facts.usdt()
    adapter._require_fresh_account_read(
        facts.observed_at, facts.read_started_monotonic, adapter.clock())
    snapshot = executor.capital_policy.risk_snapshot(executor, binding['account_id'],
        official_equity=funds['walletBalance'] + funds['unrealizedProfit'], margin=facts)
    adapter._require_fresh_account_read(
        facts.observed_at, facts.read_started_monotonic, adapter.clock())
    risk = next(value for value in snapshot.strategies if value.capital.strategy_id == binding['instance_id'])
    if not snapshot.reconciled or not risk.complete:
        return None
    holdings = executor.store.holdings(binding['account_id'], binding['instance_id'])
    account, rules, exits = {}, {}, {}
    turnover = D(0)
    for client_id, in host.owner.execution.store.db.execute(
            'SELECT client_id FROM demo_order_owners WHERE instance_id=? AND allocation_id=?',
            (binding['instance_id'], binding['allocation_id'])):
        if client_id in host.session.gateway.state.orders:
            _, notional = host.session.adapter._load(client_id)
            turnover += notional
    for symbol in runtime.strategy.spec.symbols:
        filters = host.session.symbol_context(symbol).rules.filters
        rules[symbol] = dict(step_size=D(filters['LOT_SIZE']['stepSize']),
            tick_size=D(filters['PRICE_FILTER']['tickSize']),
            min_quantity=D(filters['LOT_SIZE']['minQty']), min_notional=D(filters['MIN_NOTIONAL']['notional']))
        if runtime.strategy.binding['configuration'].get('lifecycle') == 'F11_F08':
            if host.owner.market_sources is not None:
                host.owner.market_sources.require({symbol})
            payload = None if host.owner.market_sources is None else host.owner.market_sources.book(symbol)
            book = host.session._fresh_book(payload, symbol=symbol)
            exits[symbol] = dict(book=book, filters=filters,
                max_quantity=D(filters['LOT_SIZE']['maxQty']),
                max_notional=host.session.controller.limits.max_order_notional)
        basis = sum((position.owned_cost_basis for position in risk.positions
                     if position.instrument_id == symbol), D(0))
        committed = basis + risk.capital.reserved
        available = max(D(0), min(risk.capital.cash - risk.capital.reserved,
            risk.nav - committed, risk.capital.capital - committed))
        account[symbol] = dict(inventory=holdings.get(symbol, D(0)), available=available,
            equity=risk.nav, committed=committed, turnover=turnover, account_id=binding['account_id'],
            instrument_id=symbol, market=Market.BINANCE_USDM, reconciled=True)
    return dict(package_id=runtime.package_id, grid_accounts=account, grid_rules=rules, grid_exits=exits,
        execution=dict(native_to_client=native_orders(host.owner.execution.store, binding, runtime.package_id)))
