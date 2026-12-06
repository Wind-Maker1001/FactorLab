"""Trading-phase names shared by calendar and strategy contracts."""
from enum import StrEnum


class TradingPhase(StrEnum):
    OVERNIGHT = 'OVERNIGHT'
    PRE_MARKET = 'PRE_MARKET'
    REGULAR = 'REGULAR'
    POST_MARKET = 'POST_MARKET'
    MAINTENANCE = 'MAINTENANCE'
    CLOSED = 'CLOSED'
    UNKNOWN = 'UNKNOWN'


TRADING_PHASES = frozenset(phase.value for phase in (
    TradingPhase.OVERNIGHT, TradingPhase.PRE_MARKET, TradingPhase.REGULAR, TradingPhase.POST_MARKET))
