from dataclasses import replace
from decimal import Decimal as D
from types import SimpleNamespace

from factorlab.integrations.alpaca.models import AlpacaAccount

import pytest

from examples.alpaca_balanced.strategy import BalancedPortfolio
from factorlab.integrations.alpaca.strategy_assets import StrategyAssets
from factorlab.trading.portfolio_execution import PortfolioStore
from test_alpaca_instance_runtime import Account
from test_alpaca_portfolio import NOW


@pytest.mark.parametrize('calendar_event', [None, 'phase_open', 'trading_day_open'])
def test_official_extended_assets_keep_stable_identity_and_cash_only_requirements(tmp_path, calendar_event):
    account = Account()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    assets = StrategyAssets(account, store, clock=lambda: NOW)
    spec = BalancedPortfolio('paper').describe()
    if calendar_event is not None:
        spec = replace(spec, schedule=dict(kind='calendar', calendar_id='alpaca',
            timezone='America/New_York', event=calendar_event,
            phase_policy={'version': 'EXH_V1', 'decision_phases': ['REGULAR']}))
    binding = dict(market=spec.market, account_id='paper', strategy_id=spec.strategy_id,
                   instance_id='balanced', allocation_id='balanced-usd')
    allocation = dict(currency='USD', capital=D(100))
    assets.qualify(spec, binding, allocation)
    assert [(i.instrument_id, i.symbol) for i in assets.instruments(spec.symbols)] == [
        ('official-SPY', 'SPY'), ('official-IWM', 'IWM')]
    with pytest.raises(ValueError, match='cash-only'):
        assets.qualify(replace(spec, execution=dict(spec.execution, shorting=True,
            fractional_quantities=False)), binding, allocation)
    with pytest.raises(ValueError, match='exceeds'):
        assets.qualify(spec, binding, dict(allocation, capital=D(99)))
    original = account.read_asset
    account.read_asset = lambda symbol: dict(original(symbol), id='different-security')
    with pytest.raises(ValueError, match='different payload'):
        assets.resolve('SPY')
    store.close()


@pytest.mark.parametrize('facts', [{}, dict(marginable=True, shortable=True,
                                          easy_to_borrow=True,
                                          maintenance_margin_requirement='30')])
def test_rules_preserve_official_margin_facts(tmp_path, facts):
    account = Account()
    original = account.read_asset
    account.read_asset = lambda symbol: dict(original(symbol), **facts)
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    rule = StrategyAssets(account, store, clock=lambda: NOW).rules(['SPY'])['SPY']
    assert rule.quantity_step == D('.000000001')
    assert rule.short_quantity_step == D(1)
    assert rule.marginable is facts.get('marginable', False)
    assert rule.shortable is facts.get('shortable', False)
    assert rule.easy_to_borrow is facts.get('easy_to_borrow', False)
    assert rule.maintenance_margin_requirement == (D(30) if facts else None)
    store.close()


def test_account_optional_margin_facts_preserve_old_payloads():
    payload = dict(id='paper', currency='USD', equity='100', cash='100',
                   buying_power='100', status='ACTIVE', trading_blocked=False,
                   account_blocked=False)
    old = AlpacaAccount.from_payload(payload)
    assert old.multiplier is None
    assert old.shorting_enabled is False
    assert old.maintenance_margin is None
    fields = dict(regt_buying_power='200', daytrading_buying_power='400',
                  non_marginable_buying_power='100', initial_margin='20',
                  maintenance_margin='15', last_equity='99', multiplier='2',
                  long_market_value='50', short_market_value='-10', sma='25')
    account = AlpacaAccount.from_payload(dict(payload, **fields, shorting_enabled=True,
                                            trade_suspended_by_user=True,
                                            pattern_day_trader=True, transfers_blocked=True))
    for name, value in fields.items():
        assert getattr(account, name) == D(value)
    assert account.shorting_enabled
    assert account.trade_suspended_by_user
    assert account.pattern_day_trader
    assert account.transfers_blocked


@pytest.mark.parametrize('allow_short,enabled,multiplier,asset_change,fractional,reason', [
    (False, True, D(2), {}, False, 'cash-only'),
    (True, False, D(2), {}, False, 'account'),
    (True, True, None, {}, False, 'account'),
    (True, True, D(1), {}, False, 'account'),
    (True, True, D(2), {'shortable': False}, False, 'shorting'),
    (True, True, D(2), {'easy_to_borrow': False}, False, 'shorting'),
    (True, True, D(2), {'marginable': False}, False, 'shorting'),
    (True, True, D(2), {}, True, 'whole-share'),
    (True, True, D(2), {'fractionable': False}, True, 'whole-share'),
    (True, True, D(2), {}, False, None),
])
def test_short_qualification_requires_policy_account_and_asset(
        tmp_path, allow_short, enabled, multiplier, asset_change, fractional, reason):
    account = Account()
    original = account.read_asset
    account.read_asset = lambda symbol: dict(original(symbol), **dict(
        dict(marginable=True, shortable=True, easy_to_borrow=True), **asset_change))
    account.read_account_details = lambda: SimpleNamespace(
        account_id='paper', status='ACTIVE', shorting_enabled=enabled,
        multiplier=multiplier, trading_blocked=False, account_blocked=False,
        trade_suspended_by_user=False)
    calls = []
    def policy(account_id, owner):
        calls.append((account_id, owner))
        return SimpleNamespace(allow_short=allow_short)
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    assets = StrategyAssets(account, store, clock=lambda: NOW,
                            capital_policy=SimpleNamespace(equity_margin_policy=policy))
    spec = BalancedPortfolio('paper').describe()
    spec = replace(spec, execution=dict(spec.execution, shorting=True,
                                        fractional_quantities=fractional))
    binding = dict(market=spec.market, account_id='paper', strategy_id=spec.strategy_id,
                   instance_id='balanced', allocation_id='balanced-usd')
    if reason:
        with pytest.raises(ValueError, match=reason):
            assets.qualify(spec, binding, dict(capital=D(100)))
    else:
        assets.qualify(spec, binding, dict(capital=D(100)))
    assert calls == ([] if fractional else [('paper', 'balanced')])
    store.close()


@pytest.mark.parametrize('change,reason', [
    ({'tradable': False}, 'active tradable'),
    ({'status': 'inactive'}, 'active tradable'),
    ({'class': 'crypto'}, 'active tradable'),
    ({'fractionable': False}, 'fractional'),
])
def test_official_asset_capability_refusals(tmp_path, change, reason):
    account = Account()
    original = account.read_asset
    account.read_asset = lambda symbol: dict(original(symbol), **change)
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    with pytest.raises(ValueError, match=reason):
        StrategyAssets(account, store, clock=lambda: NOW).resolve('SPY', fractional=True)
    store.close()
