"""Official US equity identity and cash-only strategy qualification."""
from decimal import Decimal as D

from factorlab.trading.contracts import Market
from factorlab.trading.portfolio_execution import InstrumentRules
from factorlab.strategies.events import ReferenceUnavailable
from .http import AlpacaError
from .market_data.inputs import Instrument


class StrategyAssetIneligible(ValueError):
    """The instance's declared asset or capability is unavailable."""


class StrategyAssets:
    def __init__(self, adapter, store, *, clock, capital_policy=None):
        self.adapter, self.store, self.clock = adapter, store, clock
        self.capital_policy = capital_policy
        self.assets = {}

    def qualify(self, spec, binding, allocation):
        spec.require_binding(binding)
        if spec.market != Market.ALPACA_US_EQUITY.value or spec.capital['currency'] != 'USD':
            raise StrategyAssetIneligible('Alpaca US equity USD binding required')
        if spec.execution.get('extended_hours', False) and (set(spec.execution['order_types']) != {'LIMIT'}
                                    or set(spec.execution['time_in_force']) != {'DAY'}):
            raise StrategyAssetIneligible('extended-hours execution requires LIMIT DAY')
        shorting = spec.execution['shorting']
        if shorting and spec.execution['fractional_quantities']:
            raise StrategyAssetIneligible('Alpaca shorting requires whole-share quantities')
        if shorting:
            policy = (None if self.capital_policy is None else
                      self.capital_policy.equity_margin_policy(
                          binding['account_id'], binding['instance_id']))
            if policy is None or not policy.allow_short:
                raise StrategyAssetIneligible('unsupported cash-only Alpaca execution requirements')
            account = self.adapter.read_account_details()
            if (not account.shorting_enabled or account.multiplier is None
                    or account.multiplier < 2 or account.status != 'ACTIVE'
                    or account.trading_blocked or account.account_blocked
                    or account.trade_suspended_by_user):
                raise StrategyAssetIneligible('Alpaca account is not enabled for margin shorting')
        if (spec.execution['reduce_only']
                or not spec.execution['order_types']
                or not set(spec.execution['order_types']) <= {'LIMIT', 'MARKET'}
                or not spec.execution['time_in_force']
                or not set(spec.execution['time_in_force']) <= {'DAY'}):
            raise StrategyAssetIneligible('unsupported cash-only Alpaca execution requirements')
        if spec.capital['requested'] > allocation['capital']:
            raise StrategyAssetIneligible('strategy requested capital exceeds its allocation')
        if not set(spec.data['data_types']) <= {'closed_bar', 'quote', 'order_event'}:
            raise StrategyAssetIneligible('unsupported Alpaca data requirements')
        schedule = spec.schedule
        if schedule['kind'] == 'calendar':
            if (schedule['calendar_id'] != 'alpaca' or schedule['timezone'] != 'America/New_York'
                    or schedule['event'] not in {'session_open', 'natural_week_open',
                                                 'phase_open', 'trading_day_open'}):
                raise StrategyAssetIneligible('unsupported Alpaca calendar schedule')
        elif (schedule['kind'] != 'interval' or type(schedule['interval_seconds']) is not int
              or not 60 <= schedule['interval_seconds'] <= 3600 or schedule['interval_seconds'] % 60):
            raise StrategyAssetIneligible('unsupported Alpaca bar interval')
        for symbol in spec.symbols:
            asset = self.resolve(symbol, fractional=spec.execution['fractional_quantities'])
            if shorting and not (asset.get('marginable', False)
                                 and asset.get('shortable', False)
                                 and asset.get('easy_to_borrow', False)):
                raise StrategyAssetIneligible('official asset is not available for shorting: ' + symbol)

    def resolve(self, symbol, *, fractional=False):
        try:
            asset = self.adapter.read_asset(symbol)
        except AlpacaError as error:
            if error.status == 404:
                raise StrategyAssetIneligible('unknown Alpaca trading asset: ' + symbol) from error
            raise
        if (asset['symbol'] != symbol or asset['class'] != 'us_equity'
                or asset['status'] != 'active' or not asset['tradable'] or not asset['id']):
            raise StrategyAssetIneligible('official asset is not an active tradable US equity: ' + symbol)
        if fractional and not asset['fractionable']:
            raise StrategyAssetIneligible('asset does not support requested fractional quantities: ' + symbol)
        key = 'alpaca-asset:' + self.adapter.read_account_details().account_id + ':' + symbol
        self.store.record_metadata(key, dict(asset_id=asset['id'], symbol=symbol, asset_class=asset['class']))
        self.assets[symbol] = asset
        return asset

    def reference_instrument(self, symbol):
        try:
            asset = self.adapter.read_asset(symbol)
        except AlpacaError as error:
            if error.status == 404:
                raise ReferenceUnavailable('unknown Alpaca reference asset: ' + symbol) from error
            raise
        if asset['symbol'] != symbol or asset['class'] != 'us_equity' or not asset['id']:
            raise ReferenceUnavailable('Alpaca reference asset identity mismatch: ' + symbol)
        return Instrument(asset['id'], symbol, self.clock())

    def instruments(self, symbols, *, at=None):
        at = self.clock() if at is None else at
        return tuple(Instrument(self.assets[symbol]['id'], symbol, at) for symbol in symbols)

    def rules(self, symbols, *, prices=None, legacy_v69=False, fractional_quantities=True,
              extended_hours=False):
        rules = {}
        for symbol in symbols:
            asset = self.resolve(symbol)
            tick = D('.01') if legacy_v69 or prices is None or prices.get(symbol, D(1)) >= 1 else D('.0001')
            rules[symbol] = InstrumentRules(
                D('.000000001') if fractional_quantities and asset['fractionable'] else D(1),
                D(1), tradable=asset['tradable'], time_in_force='DAY', price_tick=tick,
                short_quantity_step=D(1), extended_hours=extended_hours,
                limit_price_tolerance=D('.001'),
                marginable=asset.get('marginable', False),
                shortable=asset.get('shortable', False),
                easy_to_borrow=asset.get('easy_to_borrow', False),
                maintenance_margin_requirement=(
                    None if asset.get('maintenance_margin_requirement') is None
                    else D(str(asset['maintenance_margin_requirement']))))
        return rules
