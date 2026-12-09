"""Calendar-aligned, no-fill model input batches."""
from dataclasses import dataclass

import numpy as np
import pandas as pd

from factorlab.errors import ConfigurationError, SchemaError
from factorlab.models.factory import FeatureRequirement


@dataclass(frozen=True)
class InputBatch:
    """Mask is true exactly for finite observations available by decision time.

    Keys retain requested order. History dates run oldest to newest; NaT denotes
    padding before the declared calendar. Unavailable values are returned as NaN.
    """

    values: np.ndarray
    mask: np.ndarray
    keys: pd.MultiIndex
    history_dates: np.ndarray
    role: str


class HistorySampler:
    """Sample a frame or PartitionedDataset without materializing the full source.

    Endpoints are exact calendar sessions, not nearest-date queries. The source
    must retain pre-segment history; sample eligibility is supplied through keys.
    """

    def __init__(self, source, *, calendar, requirement: FeatureRequirement):
        self.source = source
        self.requirement = requirement
        self.calendar = pd.DatetimeIndex(calendar)
        if (self.calendar.empty or self.calendar.hasnans or self.calendar.has_duplicates
                or not self.calendar.is_monotonic_increasing or self.calendar.tz is not None
                or not self.calendar.equals(self.calendar.normalize())):
            raise ConfigurationError("Sorted unique daily calendar required")

    def sample(self, keys, *, role, decision_times=None):
        if role not in {"train", "validation", "test", "inference"}:
            raise ConfigurationError("Explicit model input role required")
        keys = pd.MultiIndex.from_tuples(list(keys), names=["date", "symbol"])
        dates = pd.DatetimeIndex(keys.get_level_values("date"))
        positions = self.calendar.get_indexer(dates)
        if (positions < 0).any():
            raise SchemaError("Sample endpoint outside declared calendar")
        req = self.requirement
        length = req.sequence_length
        offsets = positions[:, None] - np.arange(length - 1, -1, -1)
        inside = offsets >= 0
        history = np.full(offsets.shape, np.datetime64("NaT"), dtype="datetime64[ns]")
        history[inside] = self.calendar.to_numpy()[offsets[inside]]
        needed = pd.DatetimeIndex(np.unique(history[inside]))
        columns = ["date", "symbol", *req.ordered_columns]
        if req.availability_column:
            columns.append(req.availability_column)
        if isinstance(self.source, pd.DataFrame):
            frame = self.source.loc[self.source.date.isin(needed), columns]
        elif len(needed):
            frame = self.source.read_dates(needed).loc[:, columns]
        else:
            frame = pd.DataFrame(columns=columns)
        if frame.duplicated(["date", "symbol"]).any():
            raise SchemaError("Duplicate source observation keys")
        indexed = frame.set_index(["date", "symbol"])
        symbols = np.repeat(keys.get_level_values("symbol").to_numpy(), length)
        lookup = pd.MultiIndex.from_arrays([history.ravel(), symbols], names=keys.names)
        aligned = indexed.reindex(lookup)
        values = aligned.loc[:, req.ordered_columns].to_numpy(dtype=req.dtype, copy=True)
        values = values.reshape(len(keys), length, len(req.ordered_columns))
        mask = np.isfinite(values) & inside[:, :, None]
        if req.availability_column and decision_times is None:
            raise ConfigurationError("Explicit decision times required for available-at inputs")
        if decision_times is not None:
            if not req.availability_column:
                raise ConfigurationError("Explicit decision times require an availability column")
            decisions = pd.DatetimeIndex(pd.to_datetime(decision_times, utc=True)).tz_convert(None)
            if len(decisions) != len(keys) or decisions.hasnans:
                raise ConfigurationError("One nonmissing decision time per sample required")
            mask &= (history <= decisions.to_numpy()[:, None])[:, :, None]
            if req.availability_column:
                available = pd.to_datetime(aligned[req.availability_column], utc=True).dt.tz_convert(None).to_numpy().reshape(len(keys), length)
                mask &= (available <= decisions.to_numpy()[:, None])[:, :, None]
        values[~mask] = np.nan
        if req.representation == "tabular":
            values, mask = values[:, 0], mask[:, 0]
        return InputBatch(values, mask, keys, history, role)

    def batches(self, keys, *, role, batch_size=256, decision_times=None):
        """Bound retained history to each batch's requested calendar union."""
        if type(batch_size) is not int or batch_size < 1:
            raise ConfigurationError("Positive integer batch size required")
        keys = list(keys)
        for start in range(0, len(keys), batch_size):
            end = start + batch_size
            yield self.sample(keys[start:end], role=role,
                              decision_times=None if decision_times is None else decision_times[start:end])
