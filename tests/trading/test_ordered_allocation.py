from contextlib import closing
from dataclasses import replace
from decimal import Decimal as D

import pytest

from factorlab.trading.contracts import Market, Position, OrderEvent, OrderStatus
from factorlab.trading.portfolio_execution import PortfolioExecutor, PortfolioStore, InstrumentRules, ExecutionQuote
from factorlab.trading.portfolio_risk import PortfolioRiskLimits, EquityMarginPolicy
from factorlab.trading.control import RiskLimits
from test_portfolio_execution import Broker, NOW


def configured(tmp_path):
    broker = Broker(D(1000))
    store = PortfolioStore(tmp_path / 'ordered.sqlite')
    executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
    store.capital_policy.configure(account_id='paper', currency='USD', budget=D(1000), fee_rate=D(0))
    executor.allocate(account_id='paper', strategy_id='A', allocation_id='A', capital=D(1000),
                      initial_cash=D(1000), official_equity=D(1000))
    store.capital_policy.bind(account_id='paper', strategy_id='A', instance_id='A', allocation_id='A')
    store.capital_policy.set_limits('paper', 'A', RiskLimits(D(1000), D(1000), D(150)))
    return broker, store, executor


@pytest.mark.parametrize('sequence', [('QQQ', 'AAPL'), ('AAPL', 'QQQ')])
def test_original_sequence_sizes_before_registration_and_survives_restart(tmp_path, sequence):
    broker, store, executor = configured(tmp_path)
    with closing(store):
        identity = executor.create(account_id='paper', strategy_id='A', strategy_version='1',
            trading_session='2026-11-24', owned_symbols=sequence, weights={}, now=NOW,
            quantity_deltas={s: D(10) for s in sequence}, allocation_policy='original_order',
            order_sequence=sequence)
        account = broker.read_account()
        quotes = {s: ExecutionQuote(s, D(10), D(10), NOW, NOW, '2026-11-24', 'test') for s in sequence}
        rules = {s: InstrumentRules(D(1), D(1)) for s in sequence}
        with store.transaction():
            plan = store.plan(identity)
            executor._prepare(plan, account, D(1000), quotes, rules, NOW, None)
            store.save_plan(plan)
        children = {o['record'].snapshot.intent.instrument_id: o for o in store.orders(identity)}
        assert children[sequence[0]]['record'].snapshot.intent.quantity == D(10)
        assert children[sequence[1]]['record'].snapshot.intent.quantity == D(5)
        assert children[sequence[0]]['sequence'] == 0
        assert children[sequence[1]]['requested_quantity'] == D(10)
    with closing(PortfolioStore(tmp_path / 'ordered.sqlite')) as reopened:
        restored = PortfolioExecutor(broker, reopened, clock=lambda: NOW)
        restored.run_once(identity, equity=D(1000), quotes=quotes, rules=rules, now=NOW)
        assert [(i.instrument_id, i.quantity) for i in broker.posts] == [(sequence[0], D(10)), (sequence[1], D(5))]


def test_candidate_admission_does_not_register_future_siblings(tmp_path):
    broker, store, executor = configured(tmp_path)
    with closing(store):
        sequence = ('QQQ', 'AAPL', 'BA')
        identity = executor.create(account_id='paper', strategy_id='A', strategy_version='1',
            trading_session='2026-11-24', owned_symbols=sequence, weights={}, now=NOW,
            quantity_deltas={s: D(10) for s in sequence}, allocation_policy='original_order', order_sequence=sequence)
        quotes = {s: ExecutionQuote(s, D(10), D(10), NOW, NOW, '2026-11-24', 'test') for s in sequence}
        rules = {s: InstrumentRules(D(1), D(1)) for s in sequence}
        observed = []
        original = store.capital_policy.validate_orders
        def observe(*args, **kwargs):
            if kwargs.get('candidate_orders'):
                observed.append((kwargs['candidate_orders'][0][1]['record'].snapshot.intent.instrument_id,
                                 len(store.orders(identity))))
            return original(*args, **kwargs)
        store.capital_policy.validate_orders = observe
        executor.run_once(identity, equity=D(1000), quotes=quotes, rules=rules, now=NOW)
        assert set(observed) == {('QQQ', 0), ('AAPL', 1), ('BA', 2)}
        assert len(store.orders(identity)) == 2
        assert store.plan(identity)['unallocated']['BA'] == 'ACCOUNT_BUDGET_LIMIT'


@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize('allocation_policy', ['legacy', 'original_order'])
def test_v242_2023_03_27_actual_inputs(tmp_path, reverse, allocation_policy):
    # Decision artifact 586a572eb3c7dcd593369886b0eb9ce2ef76ffb7caa108a89a97c550bd576301.
    prices = dict(zip(('AAPL', 'ASML', 'AVGO', 'BX', 'GOOGL', 'LLY', 'MA', 'META', 'MSFT', 'QQQ', 'TSM', 'V'),
        map(D, ('159.94000244140625', '655.3699951171875', '639.0000152587891', '86',
                '104.62000274658203', '327.79998779296875', '355.57000732421875',
                '204.80999755859375', '280.5', '311.6000061035156', '92.04000091552734', '222.58999633789062'))))
    holdings = dict(zip(prices, map(D, ('118', '5', '12', '0', '64', '-6', '0', '97', '21', '40', '61', '26'))))
    deltas = dict(zip(('AVGO', 'TSM', 'AAPL', 'MSFT', 'V', 'MA', 'GOOGL', 'META', 'LLY', 'QQQ'),
                      map(D, ('-2', '-10', '21', '-3', '84', '12', '33', '-19', '-1', '7'))))
    sequence = tuple(deltas)
    if reverse:
        sequence = tuple(reversed(sequence))
    broker, store, executor = configured(tmp_path)
    with closing(store):
        margin = EquityMarginPolicy(D(100000), D(200000), D(200000), D('.5'), D('1.5'),
                                    D('.25'), D('.3'), allow_short=True)
        store.portfolio_risk.configure('paper', PortfolioRiskLimits(equity_margin={'A': margin}), {})
        for symbol, quantity in holdings.items():
            store.db.execute('INSERT INTO portfolio_claims VALUES (?,?,?,?,?,?)',
                ('paper', symbol, 'A', str(quantity), str(quantity), str(prices[symbol])))
        store.db.execute('UPDATE capital_accounts SET fee_rate=?', ('0.001',))
        store.db.execute('UPDATE portfolio_allocations SET initial_cash=?', ('16562.59949499644',))
        reduced = dict(holdings)
        account = replace(broker.read_account(), market=Market.ALPACA_US_EQUITY,
            positions=tuple(Position(s, q, prices[s], prices[s], 'USD') for s, q in holdings.items() if q),
            official_equity=D('100828.64784661376'), initial_margin=D(45000), maintenance_margin=D(25000),
            buying_power=D(150000), margin_multiplier=D(2), shorting_enabled=True,
            maintenance_requirements={s: D('.3') for s in prices})
        identity = executor.create(account_id='paper', strategy_id='A', strategy_version='v242',
            trading_session='2026-11-24', owned_symbols=tuple(prices), weights={}, now=NOW,
            quantity_deltas=deltas, allocation_policy=allocation_policy,
            order_sequence=sequence if allocation_policy == 'original_order' else None)
        quotes = {s: ExecutionQuote(s, p, p, NOW, NOW, '2026-11-24', 'artifact') for s, p in prices.items()}
        rules = {s: InstrumentRules(D(1), D(1), marginable=True, shortable=True, easy_to_borrow=True,
                                    limit_price_tolerance=D('.0005')) for s in prices}
        with store.transaction():
            plan = store.plan(identity)
            executor._prepare(plan, account, account.official_equity, quotes, rules, NOW, None)
            store.save_plan(plan)
        reductions = store.orders(identity)
        assert {o['record'].snapshot.intent.instrument_id for o in reductions} == {'AVGO', 'TSM', 'MSFT', 'META'}
        with store.transaction():
            # No unconfirmed reductions can fund the opening phase.
            assert executor._prepare(plan, account, account.official_equity, quotes, rules, NOW, None) == []
            first = reductions[0]
            intent = first['record'].snapshot.intent
            partial = intent.quantity / 2
            executor._accept(plan, first, OrderEvent(intent.client_order_id, 'broker', OrderStatus.PARTIALLY_FILLED,
                partial, intent.limit_price, NOW, 'artifact', 'partial', partial * intent.limit_price * D('.001')))
            reduced[intent.instrument_id] -= partial
            partial_account = replace(account, positions=tuple(Position(s, q, prices[s], prices[s], 'USD')
                for s, q in reduced.items() if q))
            assert executor._prepare(plan, partial_account, account.official_equity, quotes, rules, NOW, None) == []
            for order in store.orders(identity):
                intent = order['record'].snapshot.intent
                remaining = intent.quantity - order['record'].snapshot.cumulative_filled_quantity
                reduced[intent.instrument_id] -= remaining
                executor._accept(plan, order, OrderEvent(intent.client_order_id, 'broker', OrderStatus.FILLED,
                    intent.quantity, intent.limit_price, NOW, 'artifact', 'filled-' + intent.client_order_id,
                    intent.quantity * intent.limit_price * D('.001')))
            account = replace(account, positions=tuple(Position(s, q, prices[s], prices[s], 'USD')
                for s, q in reduced.items() if q))
            executor._prepare(plan, account, account.official_equity, quotes, rules, NOW, None)
            store.save_plan(plan)
        quantities = {o['record'].snapshot.intent.instrument_id: o['record'].snapshot.intent.quantity
                      for o in store.orders(identity) if o['record'].snapshot.status != OrderStatus.FILLED}
        assert quantities, plan['reasons']
        if allocation_policy == 'legacy':
            from factorlab.trading.portfolio_risk import PortfolioRiskRejected
            assert quantities == {s: abs(q) for s, q in deltas.items() if s not in ('AVGO', 'TSM', 'MSFT', 'META')}
            with pytest.raises(PortfolioRiskRejected, match='INSTANCE_GROSS_LIMIT'):
                store.capital_policy.validate_orders(account, 'A', risk_now=NOW)
        elif not reverse:
            assert quantities['AAPL'] == 21
            assert quantities['V'] == 69
            assert 'MA' not in quantities
        else:
            assert quantities['QQQ'] == 7
            assert quantities['GOOGL'] == 33
            assert quantities['MA'] == 12
            assert quantities['V'] < 69
