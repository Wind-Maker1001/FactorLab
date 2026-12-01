"""Compare bounded causal runtime replay with the fixed research target kernel."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

import numpy as np
import pandas as pd

from factorlab.research.alpha_discovery import funding_carry_scores, signed_targets
from factorlab.research.cross_sectional_data import ResearchPanel, eligibility, load_public_panel
from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
from factorlab.strategies.funding_carry_runtime import FundingCarryStrategy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('data', 'config', 'start', 'end', 'output'):
        parser.add_argument('--'+name, required=True)
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text(encoding='utf-8'))
    source = load_public_panel(args.data)
    start, end = pd.Timestamp(args.start), pd.Timestamp(args.end)
    prefix = start-pd.Timedelta(hours=1440)
    panel = ResearchPanel({s: f.loc[prefix:end-pd.Timedelta(hours=1)] for s, f in source.bars.items()},
                          source.funding, source.metadata, source.qualification)
    _, _, _, qualification = prepare_execution_panel(source, start, end)
    executable = [r['symbol'] for r in qualification if r['status'] == 'CONDITIONAL_EXECUTABLE']
    strategy = FundingCarryStrategy('research-differential', config, executable_symbols=executable)
    allowed = eligibility(panel, **config['universe'])
    raw = funding_carry_scores(panel, allowed)
    days = raw.index[raw.index.hour == config['decision_hour_utc']]
    scores = raw.rank(axis=1, pct=True).reindex(index=days, columns=executable)
    scores = scores.where(scores.notna().sum(axis=1).ge(config['minimum_assets']), axis=0)
    unused = scores*np.nan
    expected, expected_state = signed_targets(scores, unused, unused, config['portfolio'], return_state=True)
    state, actual_rows, errors = {}, {}, []
    eligible_checks = score_checks = explicit_zero_checks = 0
    peak_bars = peak_funding = 0
    # Publication at bar close / settlement effective time is an explicit historical
    # assumption, not a claim about a contemporaneously recorded network receipt.
    for opened in allowed.index:
        now = opened+pd.Timedelta(hours=1)
        symbols = {}
        for symbol in strategy.describe().symbols:
            history = {}
            if symbol in panel.bars and opened in panel.bars[symbol].index:
                bar = panel.bars[symbol].loc[opened]
                if pd.notna(bar['close']):
                    history['closed_bar'] = [dict(source='HISTORICAL_ASSUMED_PUBLICATION',
                        effective_at=now, observed_at=now, payload=dict(opened_at=opened,
                        closed_at=now, close=str(bar['close']), quote_volume=str(bar['quote_volume'])))]
            settlements = source.funding.get(symbol)
            if settlements is not None:
                events = settlements.loc[settlements.timestamp.gt(opened) & settlements.timestamp.le(now)]
                history['funding_settlement'] = [dict(source='HISTORICAL_ASSUMED_PUBLICATION',
                    effective_at=row.timestamp, observed_at=row.timestamp,
                    payload=dict(event_id=f'{symbol}:{row.timestamp.isoformat()}',
                                 funding_rate=str(row.rate), mark_price=str(row.mark)))
                    for row in events.itertuples()]
            symbols[symbol] = dict(history=history, observations={k: v[-1] for k, v in history.items() if v})
        event = dict(event_time=now, data_type='closed_bar', symbols=symbols)
        result = strategy.decide(event, state)
        state = result.state
        if opened.hour != config['decision_hour_utc']:
            if result.targets:
                errors.append(dict(time=opened.isoformat(), kind='OFF_CALENDAR_TARGET'))
            continue
        state = json.loads(json.dumps(state))
        replay = strategy.decide(event, state)
        if replay.targets or replay.state != state:
            errors.append(dict(time=opened.isoformat(), kind='RESTORE_REPLAY'))
        signal = state['signal']
        if signal['eligible'] != allowed.loc[opened].to_dict():
            errors.append(dict(time=opened.isoformat(), kind='ELIGIBILITY'))
        eligible_checks += 1
        observed_scores = pd.Series(signal['scores'], dtype=float).reindex(raw.columns)
        if not np.allclose(observed_scores, raw.loc[opened], equal_nan=True, atol=1e-12, rtol=1e-12):
            errors.append(dict(time=opened.isoformat(), kind='FUNDING_SCORE'))
        score_checks += 1
        if result.targets:
            actual_rows[opened] = {s: float(v) for s, v in result.targets.items()}
            explicit_zero_checks += sum(v == 0 for v in result.targets.values())
        peak_bars = max(peak_bars, max(map(len, state['bars'].values())))
        peak_funding = max(peak_funding, max(map(len, state['funding'].values())))
    actual = pd.DataFrame.from_dict(actual_rows, orient='index').reindex(columns=strategy.describe().symbols)
    reference = expected.reindex(columns=strategy.describe().symbols, fill_value=0.)
    if not actual.index.equals(reference.index):
        errors.append(dict(kind='TARGET_EMISSION_CALENDAR', actual=len(actual), expected=len(reference)))
    common = actual.index.intersection(reference.index)
    delta = (actual.loc[common]-reference.loc[common]).abs()
    maximum = float(delta.max().max()) if len(delta) else 0.
    if maximum > 1e-12:
        errors.append(dict(kind='TARGET_WEIGHTS', maximum_absolute_difference=maximum))
    if state['portfolio'] != expected_state:
        errors.append(dict(kind='PORTFOLIO_CONTINUATION'))
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    actual.to_csv(output/'runtime-targets.csv')
    reference.to_csv(output/'research-targets.csv')
    report = dict(status='PASS' if not errors else 'FAIL', start=start.isoformat(), end=end.isoformat(),
        warmup_start=prefix.isoformat(), publication_assumption='BAR_CLOSE_AND_SETTLEMENT_EFFECTIVE_TIME_NOT_NETWORK_RECEIPTS',
        executable_symbols=executable, qualification=qualification, eligibility_checks=eligible_checks,
        score_checks=score_checks, explicit_zero_checks=explicit_zero_checks,
        peak_bars_per_symbol=peak_bars, peak_funding_per_symbol=peak_funding,
        maximum_absolute_target_difference=maximum, errors=errors)
    (output/'verification.json').write_text(json.dumps(report, indent=2, default=str)+'\n', encoding='utf-8')
    print(json.dumps(report, default=str), flush=True)
    return 0 if not errors else 1


if __name__ == '__main__':
    raise SystemExit(main())
