"""Exchange-reported account facts; missing values stay None (UNKNOWN)."""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from factorlab.errors import DataQualityError
from .quantitative import QuantitativeObservation
from factorlab.integrations.binance.market import _decimal
from factorlab.trading import AccountSnapshot, AssetBalance, Market, Position


def instant(milliseconds):
    if type(milliseconds) is not int or milliseconds < 0:
        raise DataQualityError('invalid exchange timestamp')
    return datetime.fromtimestamp(milliseconds / 1000, timezone.utc)


def number(row, key):
    value = row.get(key)
    if type(value) is bool:
        raise DataQualityError('invalid numeric account field')
    return None if value is None else _decimal(value)


class AccountPositionConflict(DataQualityError):
    """Account Information and Position Risk observed different quantities."""


@dataclass(frozen=True)
class AccountFacts:
    """Raw authenticated read results, not public funding forecasts."""
    account_id: str
    observed_at: datetime
    assets: tuple[dict, ...]
    positions: tuple[dict, ...]
    risk: tuple[dict, ...]
    open_orders: tuple[dict, ...]
    trades: tuple[dict, ...]
    income: tuple[dict, ...]
    hedge_mode: bool | None
    symbol_config: tuple[dict, ...] = ()
    source_complete: bool = False
    can_trade: bool | None = None
    quantitative: QuantitativeObservation | None = None
    read_started_monotonic: float | None = None
    read_windows: dict[str, tuple[int, int]] | None = None

    def usdt(self):
        matches = [asset for asset in self.assets if asset.get('asset') == 'USDT']
        if len(matches) > 1:
            raise DataQualityError('conflicting USDT assets')
        row = matches[0] if matches else {}
        return {key: number(row, key) for key in (
            'walletBalance', 'availableBalance', 'marginBalance', 'unrealizedProfit',
            'initialMargin', 'maintMargin', 'positionInitialMargin', 'openOrderInitialMargin')}

    def confirmed_position_amounts(self):
        def nonzero(rows):
            amounts = {}
            for row in rows:
                symbol, side = row.get('symbol'), row.get('positionSide')
                identity = symbol, side
                if not isinstance(symbol, str) or not symbol or side not in {'BOTH', 'LONG', 'SHORT'} or identity in amounts:
                    raise DataQualityError('unusable position identity')
                amount = number(row, 'positionAmt')
                if amount is None:
                    raise DataQualityError('unusable position amount')
                amounts[identity] = amount
            return {key: value for key, value in amounts.items() if value}

        account = nonzero(self.positions)
        if not self.source_complete:
            raise DataQualityError('incomplete or conflicting positions')
        if account != nonzero(self.risk):
            raise AccountPositionConflict('incomplete or conflicting positions')
        return account

    def open_order_identities(self):
        identities = {(row.get('symbol'), row.get('clientOrderId')) for row in self.open_orders}
        if (len(identities) != len(self.open_orders)
                or any(not all(isinstance(value, str) and value for value in key) for key in identities)):
            raise DataQualityError('unusable open order identity')
        return identities

    def position_details(self):
        rows = []
        for row in self.positions:
            risk = next((r for r in self.risk if (r.get('symbol'), r.get('positionSide')) ==
                         (row.get('symbol'), row.get('positionSide'))), {})
            config = next((c for c in self.symbol_config if c.get('symbol') == row.get('symbol')), {})
            quantity = number(row, 'positionAmt')
            entry_price = number(row, 'entryPrice')
            # Account Information V3 omits entryPrice. Position Information V3
            # supplies it for the same symbol, side and observed position amount.
            if entry_price is None and quantity and number(risk, 'positionAmt') == quantity:
                entry_price = number(risk, 'entryPrice')
            position_margin = number(row, 'positionInitialMargin')
            order_margin = number(row, 'openOrderInitialMargin')
            if quantity is not None and number(risk, 'positionAmt') == quantity:
                if position_margin is None:
                    position_margin = number(risk, 'positionInitialMargin')
                if order_margin is None:
                    order_margin = number(risk, 'openOrderInitialMargin')
            rows.append({
                'symbol': row.get('symbol'), 'position_side': row.get('positionSide'),
                'quantity': quantity, 'entry_price': entry_price,
                'unrealized_pnl': number(row, 'unrealizedProfit'),
                'initial_margin': number(row, 'initialMargin'), 'maintenance_margin': number(row, 'maintMargin'),
                'position_initial_margin': position_margin,
                'open_order_initial_margin': order_margin,
                'leverage': config.get('leverage'), 'margin_type': config.get('marginType'),
                'isolated_margin': number(risk, 'isolatedMargin'),
                'liquidation_price': number(risk, 'liquidationPrice'),
                'mark_price': number(risk, 'markPrice'), 'notional': number(risk, 'notional'),
            })
        return tuple(rows)

    def funding_payments(self):
        return tuple(row for row in self.income if row.get('incomeType') == 'FUNDING_FEE')

    def shared(self, orders=(), *, reconciled=False):
        """Only project complete one-way USDT fields; never replace UNKNOWN with 0."""
        values = self.usdt()
        total, available = values['walletBalance'], values['availableBalance']
        assets = () if total is None or available is None else (AssetBalance('USDT', total, total - available),)
        positions = []
        initial_requirements, maintenance_requirements = {}, {}
        complete = self.source_complete and bool(assets) and self.hedge_mode is False
        for row in self.position_details():
            quantity = row['quantity']
            if quantity is None:
                complete = False
                continue
            if quantity == 0:
                continue
            if row['position_side'] != 'BOTH' or row['entry_price'] is None or row['mark_price'] is None:
                complete = False
                continue
            positions.append(Position(row['symbol'], quantity, row['entry_price'], row['mark_price'], 'USDT'))
            notional = abs(quantity) * row['mark_price']
            if notional:
                if row['position_initial_margin'] is not None:
                    initial_requirements[row['symbol']] = row['position_initial_margin'] / notional
                if row['maintenance_margin'] is not None:
                    maintenance_requirements[row['symbol']] = row['maintenance_margin'] / notional
        equity = values['marginBalance']
        unrealized = values['unrealizedProfit']
        if equity is None and total is not None and unrealized is not None:
            equity = total + unrealized
        return AccountSnapshot(Market.BINANCE_USDM, self.account_id, assets, tuple(positions), tuple(orders),
            self.observed_at, reconciled and complete, official_equity=equity, official_cash=total,
            official_available=available, initial_margin=values['initialMargin'],
            maintenance_margin=values['maintMargin'], initial_requirements=initial_requirements,
            maintenance_requirements=maintenance_requirements,
            unrealized_pnl=unrealized, official_order_ids=tuple(
                row['clientOrderId'] for row in self.open_orders))
