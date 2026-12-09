"""Observed derivative bar and funding records; conflicting duplicates are errors."""
from factorlab.errors import DataQualityError

BAR_COLUMNS = ['open_time', 'close_time', 'open', 'high', 'low', 'close', 'volume',
               'quote_volume', 'trade_count', 'taker_buy_volume', 'taker_buy_quote_volume']
FUNDING_COLUMNS = ['funding_time', 'funding_rate', 'mark_price', 'rate_type']


def deduplicate(frame, keys):
    if frame.empty:
        return frame.reset_index(drop=True)
    unique = frame.drop_duplicates()
    if unique.duplicated(keys).any():
        raise DataQualityError('conflicting duplicate market records')
    return unique.sort_values(keys, kind='stable').reset_index(drop=True)


