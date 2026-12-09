"""Qualified raw-price feature/label panels and execution adapters."""
from factorlab.data.hub.price_consumption import execution_bars, require_fields
from factorlab.data.research_input import PRICES, build_panel


def build_raw_panel(result, members, calendar, config, *, identity, snapshot, refs,
                    target, history_sessions, holding_sessions, data_source):
    """Qualify raw inputs without establishing PIT or tradability."""
    requirements = {field: ("RAW_LABEL", "CNY/share") for field in PRICES}
    require_fields(result, requirements, identity=identity)
    require_fields(result, {field: ("RAW_FACTOR", "CNY/share") for field in PRICES}, identity=identity)
    frame = require_fields(result, {"volume": ("UNIT_FACTOR", "shares")}, identity=identity)
    data, profile, snapshot, refs = build_panel(frame, members, calendar, config,
        snapshot=snapshot, refs=refs, target=target, history_sessions=history_sessions,
        holding_sessions=holding_sessions, data_source=data_source)
    data.attrs["price_consumption"] = {"source_id": identity[0], "data_version": identity[1],
                                       "purpose": "RAW_LABEL_AND_FACTOR", "pit": "UNVERIFIED"}
    return data, profile, snapshot, refs


def run_execution(engine, scores, result, benchmark, *, identity, **kwargs):
    """Qualify market marks; benchmark and book valuations retain separate contracts."""
    bars = execution_bars(result, identity=identity, config=engine.config, **kwargs)
    output = engine.run(scores, bars, benchmark)
    output.nav.attrs["price_consumption"] = bars.attrs["price_consumption"]
    return output
