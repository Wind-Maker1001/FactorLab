"""Prepare original strategy history in an isolated cache, without running a strategy."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile

import pandas as pd

from factorlab.integrations.alpaca.http import AlpacaConfig, PaperHTTP
from factorlab.integrations.alpaca.corporate_actions import read_announcements
from factorlab.integrations.alpaca.market_data.cache import MarketCache
from factorlab.integrations.alpaca.market_data.client import Credentials, MarketDataClient
from factorlab.integrations.alpaca.market_data.inputs import Instrument
from factorlab.integrations.alpaca.market_data.service import MarketDataService
from factorlab.strategies.qlib_blend_ridge import extract_frozen_artifact_from_module_source
from factorlab.strategies.v69 import ASSETS


def collect(*, credential_file, cutoff, execution_session, releases, packages):
    config = AlpacaConfig.from_file(credential_file)
    client = MarketDataClient(Credentials(config.key_id, config.secret_key), feed='iex', attempts=1)
    at = pd.Timestamp.now(tz='UTC')
    result = dict(observed_at=str(at), purpose='READ_ONLY_PREPARATION_NOT_STRATEGY_DECISION', feed='iex')
    with tempfile.TemporaryDirectory(prefix='p11-02-readonly-inputs-') as directory:
        service = MarketDataService.connect(client, MarketCache(Path(directory)),
            start=str((pd.Timestamp(cutoff) - pd.Timedelta(days=400)).date()), end=execution_session)
        days = service.calendar.schedule.loc[:cutoff].index[-252:]
        instruments = tuple(Instrument(symbol, symbol, at) for symbol in ASSETS)
        history = service.prepare_history(instruments, start=days[0], end=days[-1],
                                          adjustment_basis='yahoo_ratio')
        cutoff_close = service.calendar.schedule.loc[cutoff, 'close']
        result['calendar'] = dict(count=len(days), first=str(days[0]), last=str(days[-1]),
            signal_cutoff=str(cutoff_close),
            execution_open=str(service.calendar.schedule.loc[execution_session, 'open']))
        result['assets'] = {}
        for instrument in instruments:
            frame = history.bars.loc[history.bars.instrument_id == instrument.instrument_id]
            sessions = pd.DatetimeIndex(frame.session)
            result['assets'][instrument.symbol] = dict(raw_rows=len(frame),
                exact_session_sequence=sessions.equals(days),
                missing_sessions=[str(day.date()) for day in days.difference(sessions)],
                raw_complete=bool(frame.complete.all()),
                adjusted_complete=bool(frame.adjusted_bar_complete.all()),
                no_future_closes=bool((frame.closed_at <= cutoff_close).all()),
                adjusted_close_missing=int(history.adjusted_close[instrument.instrument_id].isna().sum()),
                adjusted_volume_missing=int(history.adjusted_volume[instrument.instrument_id].isna().sum()))
        result['history_http_requests'] = len(client.evidence)
    http = PaperHTTP(config)
    announcements = read_announcements(http, since=cutoff, until=execution_session)
    result['corporate_actions'] = dict(since=cutoff, until=execution_session,
        unique_announcements=len(announcements), affected_original_assets=[row for row in announcements
            if {row.get('initiating_symbol'), row.get('target_symbol')} & set(ASSETS)])
    result['models'] = {}
    for package in packages:
        artifact = extract_frozen_artifact_from_module_source(
            (releases / package / 'model_artifact.py').read_text())
        result['models'][package] = dict(artifact_sha256=artifact['artifact_sha256'],
            provenance=artifact['provenance'], covered_end=artifact['covered_end'],
            model=artifact['models'][cutoff[:7]],
            validation='VALIDATED_FROZEN_ARTIFACT_NO_FIT')
    result['completed_at'] = datetime.now(timezone.utc).isoformat()
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credential-file', required=True)
    parser.add_argument('--cutoff', required=True)
    parser.add_argument('--execution-session', required=True)
    parser.add_argument('--releases', type=Path, required=True)
    parser.add_argument('--packages', nargs='+', required=True)
    print(json.dumps(collect(**vars(parser.parse_args())), indent=2, default=str))
