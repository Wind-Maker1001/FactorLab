"""Process-local immutable market records for full-history research events."""
from collections import Counter
from copy import deepcopy
from sys import getsizeof

import pandas as pd


class _Record(dict):
    def _readonly(self, *args, **kwargs):
        raise TypeError('research market records are immutable')

    __setitem__ = __delitem__ = clear = pop = popitem = setdefault = update = __ior__ = _readonly

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self


def _record(**values):
    return _Record(values)


class FrozenInputSession:
    """Own one source revision; expose only complete pre-execution prefixes.

    Identity includes data and action revisions, price basis and calendar semantics.
    Revisions require a new session. Account state is never retained here.
    """

    def __init__(self, configuration, bars, benchmark, *, identity):
        required = {'source', 'dataset_version', 'action_version', 'price_basis',
                    'calendar', 'timezone', 'open', 'close'}
        if not required <= identity.keys() or any(not identity[k] for k in required):
            raise ValueError('explicit source revision and calendar semantics required')
        self._configuration = deepcopy(configuration)
        self._identity = deepcopy(identity)
        self._benchmark = benchmark.copy(deep=True)
        self._bars = {s: bars[s].reindex(self._benchmark.index)[['close', 'volume', 'open']]
                      .copy(deep=True) for s in configuration['input_columns']}
        self._records = {s: [] for s in self._bars}
        self._index_records = []
        self._calendar = []
        self.stats = Counter()

    @property
    def identity(self):
        return dict(self._identity, input_columns=tuple(self._bars),
            trade_symbols=tuple(self._configuration['trade_symbols']),
            symbol_mapping=deepcopy(self._configuration['symbol_mapping']),
            benchmark_series=self._configuration['benchmark_series'])

    def _extend(self, stop):
        source = self._identity['source']
        for pos in range(len(self._calendar), stop):
            day = self._benchmark.index[pos]
            date = str(day.date())
            stamp = (pd.Timestamp(day).tz_localize(self._identity['timezone'])
                     + pd.Timedelta(self._identity['close'] + ':00')).tz_convert('UTC').to_pydatetime()
            self.stats['close_time_conversions'] += 1
            self._calendar.append(_record(date=date, open=self._identity['open'], close=self._identity['close']))
            for symbol, frame in self._bars.items():
                values = frame.iloc[pos]
                payload = _record(session=date, price_basis=self._identity['price_basis'],
                    interval_seconds=86400, **{'adjusted_' + field:
                        None if pd.isna(values[field]) else float(values[field])
                        for field in ('close', 'volume', 'open')})
                self._records[symbol].append(_record(observed_at=stamp, effective_at=stamp,
                    source=source, payload=payload))
                self.stats['market_records_constructed'] += 1
            self._index_records.append(_record(observed_at=stamp, effective_at=stamp,
                source=source, payload=_record(session=date, close=float(self._benchmark.iloc[pos]))))
            self.stats['benchmark_records_constructed'] += 1

    def event(self, *, execution, binding, allocation, factors, history_limit=None):
        cfg = self._configuration
        day = pd.Timestamp(execution)
        stop = int(self._benchmark.index.searchsorted(day, side='left'))
        limit = stop if history_limit is None else history_limit
        if limit <= 0 or stop < limit:
            raise ValueError('insufficient frozen signal warmup')
        self._extend(stop)
        start = stop - limit
        dates = self._benchmark.index[start:stop]
        symbols, references = {}, {}
        for symbol, records in self._records.items():
            history = records[start:stop]
            envelope = dict(watermark='frozen-research-snapshot',
                observations={'closed_bar': history[-1]}, history={'closed_bar': history})
            target = symbols if symbol in cfg['trade_symbols'] else references
            target[cfg['symbol_mapping'][symbol]] = envelope
        calendar = self._calendar[start:stop] + [_record(date=str(day.date()),
            open=self._identity['open'], close=self._identity['close'])]
        self.stats['events'] += 1
        return dict(protocol='FACTORLAB_DECISION_V2', binding=deepcopy(binding),
            event_id=str(day.date()), event_time=(day.tz_localize(self._identity['timezone'])
                + pd.Timedelta(self._identity['open'] + ':00')).tz_convert('UTC').to_pydatetime(),
            data_type='closed_bar', symbols=symbols, references=references, account={},
            allocation=deepcopy(allocation), context=dict(execution_session=str(day.date()),
                calendar=calendar, coverage_start=str(dates[0].date()), coverage_end=str(day.date()),
                factors=deepcopy(factors), benchmark={cfg['benchmark_series']:
                    dict(series_id=cfg['benchmark_series'], history=self._index_records[start:stop])}))

    @property
    def retained_bytes(self):
        """Owned input and record bytes, counting shared objects once."""
        seen = set()
        def size(value):
            if id(value) in seen:
                return 0
            seen.add(id(value))
            total = getsizeof(value)
            if isinstance(value, dict):
                total += sum(size(k) + size(v) for k, v in value.items())
            elif isinstance(value, (list, tuple)):
                total += sum(size(v) for v in value)
            return total
        return (sum(int(frame.memory_usage(index=True, deep=True).sum()) for frame in self._bars.values())
                + int(self._benchmark.memory_usage(index=True, deep=True))
                + size((self._records, self._index_records, self._calendar)))
