from factorlab.integrations.alpaca import models as alpaca_maintenance
from contextlib import closing
from dataclasses import replace
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from factorlab.trading.contracts import OrderIntent, OrderSnapshot, OrderType, Side, Market, Position
from factorlab.trading.portfolio_execution import PortfolioStore
from factorlab.trading.portfolio_risk import EquityMarginPolicy, PortfolioRiskLimits
from test_dynamic_capital import funded
from test_portfolio_execution import Broker, NOW


def policy(**changes):
    return replace(EquityMarginPolicy(D(2000), D(1000), D(1000), D('.5'), D('1.5'),
                                     D('.25'), D('.3'), allow_short=True), **changes)


@pytest.mark.parametrize('changes', [dict(long_initial_rate=D('.49')),
                                     dict(short_initial_rate=D('1.49'))])
def test_initial_reservation_rates_cannot_be_configured_below_floor(changes):
    with pytest.raises(ValueError, match='reservation floors'):
        policy(**changes)


def observation():
    original = replace(Broker().read_account(), official_equity=D(1000),
                       initial_margin=D(0), cumulative_external_cash_flow=D(0))
    return SimpleNamespace(**(vars(original) | dict(buying_power=D(2000), maintenance_margin=D(0),
                                                  maintenance_requirements={'AAPL': D('.3')})))


def test_margin_authorization_is_instance_specific_and_persisted(tmp_path):
    path = tmp_path / 'capital.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        store.portfolio_risk.equity_maintenance = alpaca_maintenance
        assert store.capital_policy.equity_margin_policy('paper', 'A') is None
        limits = PortfolioRiskLimits(equity_margin={'A': policy()})
        store.portfolio_risk.configure('paper', limits, {})
        assert store.portfolio_risk.config('paper')[0] == limits
        assert store.capital_policy.equity_margin_allowance('paper', 'A') == policy()
        assert store.capital_policy.equity_margin_policy('paper', 'B') is None


def test_pending_short_reserves_margin_without_creating_buying_power(tmp_path):
    path = tmp_path / 'capital.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        store.portfolio_risk.equity_maintenance = alpaca_maintenance
        limits = PortfolioRiskLimits(equity_margin={'A': policy()})
        store.portfolio_risk.configure('paper', limits, {})
        intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.SELL,
                             OrderType.LIMIT, D(2), D(100), 'short')
        risk = store.portfolio_risk
        risk.pending_orders = lambda _: [('A', intent, D(100))]
        snapshot, openings = risk.observe(observation(), 'USD', NOW, (limits, {}))
        assert snapshot.projected_gross_exposure == D(200)
        assert snapshot.projected_net_exposure == D(-200)
        assert snapshot.projected_initial_margin == D(300)
        assert snapshot.projected_maintenance_margin == D(60)
        assert snapshot.projected_buying_power == D(1700)
        assert risk.reason(limits, snapshot, openings['short']) == ''
        denied = replace(limits, equity_margin={'A': policy(allow_short=False)})
        assert risk.reason(denied, snapshot, openings['short']) == 'PORTFOLIO_SHORT_NOT_AUTHORIZED'
        capped = replace(limits, equity_margin={'A': policy(max_initial_margin=D(299))})
        assert risk.reason(capped, snapshot, openings['short']) == 'PORTFOLIO_INSTANCE_INITIAL_MARGIN_LIMIT'


def test_pending_cover_keeps_gross_and_reserves_buying_power(tmp_path):
    path = tmp_path / 'capital.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        store.portfolio_risk.equity_maintenance = alpaca_maintenance
        store.db.execute('INSERT INTO portfolio_claims VALUES (?,?,?,?,?,?)',
                         ('paper', 'AAPL', 'A', '-2', '-2', '100'))
        limits = PortfolioRiskLimits(equity_margin={'A': policy()})
        store.portfolio_risk.configure('paper', limits, {})
        account = observation()
        account.positions = (Position('AAPL', D(-2), D(100), D(100), 'USD'),)
        account.initial_margin = D(300)
        account.maintenance_margin = D(60)
        intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.BUY,
                             OrderType.LIMIT, D(1), D(100), 'cover')
        risk = store.portfolio_risk
        risk.pending_orders = lambda _: [('A', intent, D(100))]
        snapshot, openings = risk.observe(account, 'USD', NOW, (limits, {}))
        assert not openings
        assert snapshot.orders['cover'].effect == 'REDUCE'
        assert snapshot.projected_gross_exposure == D(200)
        assert snapshot.projected_net_exposure == D(-200)
        assert snapshot.projected_initial_margin == D(300)
        assert snapshot.projected_maintenance_margin == D(60)
        assert snapshot.projected_buying_power == D(1900)


def test_pending_covers_share_remaining_close_capacity(tmp_path):
    path = tmp_path / 'capital.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        store.portfolio_risk.equity_maintenance = alpaca_maintenance
        store.db.execute('INSERT INTO portfolio_claims VALUES (?,?,?,?,?,?)',
                         ('paper', 'AAPL', 'A', '-2', '-2', '100'))
        limits = PortfolioRiskLimits(equity_margin={'A': policy()})
        store.portfolio_risk.configure('paper', limits, {})
        account = observation()
        account.positions = (Position('AAPL', D(-2), D(100), D(100), 'USD'),)
        first = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.BUY,
                            OrderType.LIMIT, D(2), D(100), 'first-cover')
        second = replace(first, client_order_id='second-cover')
        store.portfolio_risk.pending_orders = lambda _: [('A', first, D(100)), ('A', second, D(100))]
        snapshot, openings = store.portfolio_risk.observe(account, 'USD', NOW, (limits, {}))
        assert snapshot.orders['first-cover'].effect == 'CLOSE'
        assert snapshot.orders['second-cover'].effect == 'OPEN'
        assert set(openings) == {'second-cover'}


def test_broker_equity_missing_uses_unknown_rejection(tmp_path):
    path = tmp_path / 'capital.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        store.portfolio_risk.equity_maintenance = alpaca_maintenance
        limits = PortfolioRiskLimits(equity_margin={'A': policy(initial_margin_basis='broker_equity')})
        store.portfolio_risk.configure('paper', limits, {})
        account = observation()
        account.official_equity = None
        intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.BUY,
                             OrderType.LIMIT, D(1), D(100), 'opening')
        store.portfolio_risk.pending_orders = lambda _: [('A', intent, D(100))]
        snapshot, openings = store.portfolio_risk.observe(account, 'USD', NOW, (limits, {}))
        snapshot = replace(snapshot, official_equity=None)
        assert store.portfolio_risk.reason(limits, snapshot, openings['opening']) == 'PORTFOLIO_UNKNOWN_INITIAL_MARGIN'


def test_official_maintenance_and_order_rates_override_configured_rates(tmp_path):
    path = tmp_path / 'capital.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        store.portfolio_risk.equity_maintenance = alpaca_maintenance
        limits = PortfolioRiskLimits(equity_margin={'A': policy()})
        store.portfolio_risk.configure('paper', limits, {})
        account = observation()
        account.maintenance_requirements = {'AAPL': D('1')}
        intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.SELL,
                             OrderType.LIMIT, D(2), D(4), 'low-price-short')
        order = {'record': SimpleNamespace(snapshot=OrderSnapshot(intent)),
                 'uncertain': False, 'reservation_price': D(4),
                 'initial_margin_rate': D(2), 'maintenance_margin_rate': D('2.5')}
        snapshot, _ = store.portfolio_risk.observe(account, 'USD', NOW, (limits, {}),
                                                  orders=[('A', order)])
        assert snapshot.projected_initial_margin == D(16)
        assert snapshot.projected_maintenance_margin == D(20)
        assert snapshot.equity_margin_usage['A']['maintenance'] == D(20)


def test_long_symbol_cap_uses_instance_nav(tmp_path):
    path = tmp_path / 'capital.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        store.portfolio_risk.equity_maintenance = alpaca_maintenance
        limits = PortfolioRiskLimits(equity_margin={'A': policy(max_long_symbol_weight=D('.4'))})
        store.portfolio_risk.configure('paper', limits, {})
        intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.BUY,
                             OrderType.LIMIT, D(2), D(100), 'long')
        store.portfolio_risk.pending_orders = lambda _: [('A', intent, D(100))]
        snapshot, openings = store.portfolio_risk.observe(observation(), 'USD', NOW, (limits, {}))
        assert snapshot.equity_margin_usage['A']['nav'] == D(400)
        assert store.portfolio_risk.reason(limits, snapshot, openings['long']) == 'PORTFOLIO_LONG_SYMBOL_WEIGHT_LIMIT'


def test_unsettled_research_cost_reduces_concentration_nav(tmp_path):
    from factorlab.trading.equity_financing import EconomicCharges
    path = tmp_path / 'capital.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        store.portfolio_risk.equity_maintenance = alpaca_maintenance
        limits = PortfolioRiskLimits(equity_margin={'A': policy(max_long_symbol_weight=D('.5'))})
        store.portfolio_risk.configure('paper', limits, {})
        EconomicCharges(store).record(account_id='paper', charge_id='estimate',
            obligation_id='borrow-day', kind='BORROW_FEE', source='SIMULATED',
            amount=D(100), currency='USD', instrument_id='AAPL', effective_at=NOW,
            attribution_at=NOW, owner_weights={'A': D(1)},
            evidence={'source': 'explicit test model', 'ownership': 'historical allocation'})
        intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.BUY,
                             OrderType.LIMIT, D(2), D(100), 'long')
        store.portfolio_risk.pending_orders = lambda _: [('A', intent, D(100))]
        snapshot, openings = store.portfolio_risk.observe(observation(), 'USD', NOW, (limits, {}))
        assert snapshot.equity_margin_usage['A']['nav'] == D(300)
        assert store.portfolio_risk.reason(limits, snapshot, openings['long']) == 'PORTFOLIO_LONG_SYMBOL_WEIGHT_LIMIT'


def test_reflected_short_is_not_double_reserved(tmp_path):
    path = tmp_path / 'capital.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        store.portfolio_risk.equity_maintenance = alpaca_maintenance
        limits = PortfolioRiskLimits(equity_margin={'A': policy()})
        store.portfolio_risk.configure('paper', limits, {})
        intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.SELL,
                             OrderType.LIMIT, D(2), D(100), 'short')
        account = observation()
        account.open_orders = (OrderSnapshot(intent),)
        account.official_order_ids = ('short',)
        risk = store.portfolio_risk
        risk.pending_orders = lambda _: [('A', intent, D(100))]
        snapshot, _ = risk.observe(account, 'USD', NOW, (limits, {}))
        assert 'order_ownership' in snapshot.missing
        assert snapshot.projected_buying_power == D(2000)


@pytest.mark.parametrize('nav,quantity,reason', [
    ('600', '10', ''), ('300', '10', 'PORTFOLIO_INSTANCE_GROSS_LIMIT'),
    ('0', '1', 'PORTFOLIO_INSTANCE_GROSS_LIMIT'),
    ('-100', '1', 'PORTFOLIO_INSTANCE_GROSS_LIMIT'),
])
def test_dynamic_gross_uses_current_owner_nav(tmp_path, nav, quantity, reason):
    from factorlab.trading.portfolio_accounting import ResearchAdjustment
    path = tmp_path / 'capital.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        store.portfolio_risk.equity_maintenance = alpaca_maintenance
        limits = PortfolioRiskLimits(equity_margin={'A': policy(
            max_gross_exposure=None, max_gross_nav_ratio=D('1.85'))})
        store.portfolio_risk.configure('paper', limits, {})
        observed = []
        def adjustments(account, owner, *, currency, through):
            observed.append((account, owner, currency, through))
            return (ResearchAdjustment('recognized', 'DIVIDEND_OR_COST', D(nav) - D(400)),)
        store.portfolio_risk.research_adjustments = adjustments
        intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.BUY,
                             OrderType.LIMIT, D(quantity), D(100), 'dynamic')
        risk = store.portfolio_risk
        risk.pending_orders = lambda _: [('A', intent, D(100))]
        snapshot, openings = risk.observe(observation(), 'USD', NOW, (limits, {}))
        assert snapshot.equity_margin_usage['A']['nav'] == D(nav)
        assert snapshot.official_equity == D(1000)
        assert store.cash('paper', 'A', reserve=False) == D(400)
        assert observed == [('paper', 'A', 'USD', NOW)]
        assert risk.reason(limits, snapshot, openings['dynamic']) == reason


@pytest.mark.parametrize('mark,nav,reason', [
    ('200', '600', ''), ('50', '300', 'PORTFOLIO_INSTANCE_GROSS_LIMIT')])
def test_dynamic_nav_marks_confirmed_holdings(tmp_path, mark, nav, reason):
    path = tmp_path / 'capital.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        store.portfolio_risk.equity_maintenance = alpaca_maintenance
        store.db.execute('INSERT INTO portfolio_claims VALUES (?,?,?,?,?,?)',
                         ('paper', 'AAPL', 'A', '2', '2', '100'))
        # Owner cash is reduced by the original purchase; marks change only NAV.
        store.cash = lambda *_, **__: D(200)
        limits = PortfolioRiskLimits(equity_margin={'A': policy(
            max_gross_exposure=None, max_gross_nav_ratio=D('1.85'))})
        store.portfolio_risk.configure('paper', limits, {})
        account = observation()
        account.positions = (Position('AAPL', D(2), D(100), D(mark), 'USD'),)
        intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.BUY,
                             OrderType.LIMIT, D(5), D(100), 'marked')
        risk = store.portfolio_risk
        risk.pending_orders = lambda _: [('A', intent, D(100))]
        snapshot, openings = risk.observe(account, 'USD', NOW, (limits, {}))
        assert snapshot.equity_margin_usage['A']['nav'] == D(nav)
        assert risk.reason(limits, snapshot, openings['marked']) == reason


def test_dynamic_effective_cap_and_independent_fixed_ceiling(tmp_path):
    path = tmp_path / 'capital.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        store.portfolio_risk.equity_maintenance = alpaca_maintenance
        dynamic = policy(max_gross_exposure=None, max_gross_nav_ratio=D('1.85'),
                         max_effective_gross_nav_ratio=D('2.10'))
        limits = PortfolioRiskLimits(equity_margin={'A': dynamic})
        store.portfolio_risk.configure('paper', limits, {'AAPL': D(3)})
        intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.BUY,
                             OrderType.LIMIT, D(3), D(100), 'leveraged')
        risk = store.portfolio_risk
        risk.pending_orders = lambda _: [('A', intent, D(100))]
        snapshot, openings = risk.observe(observation(), 'USD', NOW, (limits, {'AAPL': D(3)}))
        assert snapshot.equity_margin_usage['A']['effective'] == D(900)
        assert risk.reason(limits, snapshot, openings['leveraged']) == 'PORTFOLIO_INSTANCE_EFFECTIVE_GROSS_LIMIT'
        fixed = replace(limits, equity_margin={'A': replace(dynamic, max_gross_exposure=D(299))})
        assert risk.reason(fixed, snapshot, openings['leveraged']) == 'PORTFOLIO_INSTANCE_GROSS_LIMIT'


@pytest.mark.parametrize('field,value,reason', [
    ('projected_buying_power', '-1', 'PORTFOLIO_BUYING_POWER_LIMIT'),
    ('projected_initial_margin', '1001', 'PORTFOLIO_INITIAL_MARGIN_LIMIT'),
    ('projected_maintenance_margin', '1001', 'PORTFOLIO_MAINTENANCE_MARGIN_LIMIT'),
])
def test_nullable_usd_ceilings_keep_broker_constraints(tmp_path, field, value, reason):
    path = tmp_path / 'capital.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        store.portfolio_risk.equity_maintenance = alpaca_maintenance
        limits = PortfolioRiskLimits(equity_margin={'A': policy(
            max_gross_exposure=None, max_initial_margin=None, max_maintenance_margin=None,
            max_gross_nav_ratio=D('1.85'))})
        store.portfolio_risk.configure('paper', limits, {})
        intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.BUY,
                             OrderType.LIMIT, D(1), D(100), 'broker-boundary')
        risk = store.portfolio_risk
        risk.pending_orders = lambda _: [('A', intent, D(100))]
        snapshot, openings = risk.observe(observation(), 'USD', NOW, (limits, {}))
        snapshot = replace(snapshot, **{field: D(value)})
        assert risk.reason(limits, snapshot, openings['broker-boundary']) == reason


def test_dynamic_policy_config_round_trip_and_legacy_defaults(tmp_path):
    from dataclasses import asdict
    path = tmp_path / 'capital.db'
    funded(path)
    dynamic = policy(max_gross_exposure=None, max_gross_nav_ratio=D('1.85'),
                     max_effective_gross_nav_ratio=D('2.10'))
    limits = PortfolioRiskLimits.from_config({'equity_margin': {'A': asdict(dynamic)}})
    with closing(PortfolioStore(path)) as store:
        store.portfolio_risk.equity_maintenance = alpaca_maintenance
        store.portfolio_risk.configure('paper', limits, {})
    with closing(PortfolioStore(path)) as store:
        store.portfolio_risk.equity_maintenance = alpaca_maintenance
        assert store.portfolio_risk.config('paper')[0] == limits
    legacy = asdict(policy())
    del legacy['max_gross_nav_ratio'], legacy['max_effective_gross_nav_ratio']
    restored = PortfolioRiskLimits.from_config({'equity_margin': {'A': legacy}})
    assert restored.equity_margin['A'] == policy()
