"""Bind observed spot/perpetual pairs without computing strategy outcomes."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

import pandas as pd
from factorlab.dataset.identity import file_hash
from factorlab.research.automatic import write_json
from factorlab.research.cross_sectional_data import load_public_panel, eligibility
from factorlab.research.cross_sectional_economic_data import prepare_execution_panel


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('protocol', 'execution', 'perpetual', 'spot', 'terminal-funding', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    protocol = json.loads(args.protocol.read_text(encoding='utf-8'))
    original = json.loads((root/protocol['original_config']).read_text(encoding='utf-8'))
    execution = json.loads(args.execution.read_text(encoding='utf-8'))
    survey = json.loads((args.spot/'survey.json').read_text(encoding='utf-8'))
    if survey['protocol_sha256'] != file_hash(args.protocol):
        raise ValueError('spot acquisition must bind the unchanged pre-outcome protocol')
    panel = load_public_panel(args.perpetual)
    start, end = original['data']['start'], original['data']['end']
    grid = pd.date_range(start, pd.Timestamp(end)-pd.Timedelta(hours=1), freq='h')
    allowed = eligibility(panel, **original['universe']).reindex(grid, fill_value=False)
    perp, funding, rules, qualification = prepare_execution_panel(panel, start, end)
    args.output.mkdir(parents=True, exist_ok=False)
    assets, identities, exclusions = {}, {}, []
    for symbol in sorted(panel.bars):
        spot_path = args.spot/symbol/'bars_1h.parquet'
        spot_rule_path = args.spot/symbol/'current_rules.json'
        if symbol not in rules or not spot_path.exists():
            exclusions.append(dict(symbol=symbol, reason='MISSING_PAIRED_EXECUTION_INPUT'))
            continue
        metadata = json.loads(spot_rule_path.read_text(encoding='utf-8'))
        filters = {r['filterType']: r for r in metadata['filters']}
        lot = filters['LOT_SIZE']
        notional = filters.get('NOTIONAL', filters.get('MIN_NOTIONAL'))
        spot_rules = dict(stepSize=lot['stepSize'], minQty=lot['minQty'],
            tickSize=filters['PRICE_FILTER']['tickSize'], minNotional=notional['minNotional'])
        frame = pd.read_parquet(spot_path)
        frame.index = pd.to_datetime(frame.pop('open_time'), utc=True)
        frame = frame.reindex(grid)
        columns = ['open', 'high', 'low', 'close', 'volume']
        frame[columns] = frame[columns].apply(pd.to_numeric)
        # Spot availability requires observed history, never future exit/survival.
        observed = frame[columns].notna().all(axis=1) & frame.close.gt(0) & frame.volume.gt(0)
        universe = original['universe']
        history = observed.rolling(universe['min_history_hours']).mean()
        recent = observed.rolling(universe['liquidity_hours']).mean()
        allowed[symbol] &= (observed & history.ge(universe['completeness_fraction'])
            & recent.ge(universe['completeness_fraction']))
        events = funding[symbol]
        terminal_path = args.terminal_funding/symbol/'funding.parquet'
        tail = pd.read_parquet(terminal_path).rename(columns={
            'funding_time':'timestamp', 'funding_rate':'rate', 'mark_price':'mark'})
        tail['timestamp'] = pd.to_datetime(tail.timestamp, utc=True)
        tail[['rate', 'mark']] = tail[['rate', 'mark']].astype(float)
        events = pd.concat([events.loc[events.timestamp < pd.Timestamp(end)],
            tail.loc[tail.timestamp == pd.Timestamp(end)]], ignore_index=True)
        folder = args.output/symbol
        folder.mkdir()
        frame[columns].rename_axis('open_time').to_parquet(folder/'spot.parquet')
        perp[symbol].rename_axis('open_time').to_parquet(folder/'perpetual.parquet')
        events.to_csv(folder/'funding.csv', index=False)
        assets[symbol] = dict(spot_bars=str((folder/'spot.parquet').resolve()),
            perpetual_bars=str((folder/'perpetual.parquet').resolve()),
            funding=str((folder/'funding.csv').resolve()), spot_rules=spot_rules,
            perpetual_rules=rules[symbol])
        for path in (spot_path, spot_rule_path, terminal_path,
                     args.perpetual/symbol/'bars_1h.parquet',
                     args.perpetual/symbol/'funding.parquet',
                     args.perpetual/symbol/'current_rules.json'):
            identities[str(path.resolve())] = file_hash(path)
    allowed = allowed.reindex(columns=sorted(assets))
    allowed.rename_axis('open_time').to_parquet(args.output/'eligibility.parquet')
    frozen = dict(protocol, status='FROZEN', basis_execution=execution)
    write_json(args.output/'protocol.json', frozen)
    write_json(args.output/'manifest.json', dict(assets=assets,
        eligibility=str((args.output/'eligibility.parquet').resolve()),
        execution=dict(fee_rate=original['execution']['fee_rate'],
            slippage_bps=original['execution']['slippage_bps'],
            participation=original['execution']['participation'],
            reserve_policy=dict(trigger=.1, restore=.2))))
    write_json(args.output/'binding.json', dict(status='PRE_OUTCOME_INPUT_BINDING',
        protocol_sha256=file_hash(args.protocol), execution_sha256=file_hash(args.execution),
        source_sha256=file_hash(Path(__file__)), inputs=identities,
        qualification=qualification, exclusions=exclusions,
        spot_qualification='OBSERVED_POSITIVE_VOLUME_AND_ORIGINAL_HISTORY_COMPLETENESS;PERPETUAL_ORIGINAL_LIQUIDITY',
        current_rule_snapshot_not_historical=True))
    print(json.dumps(dict(paired_assets=len(assets), excluded=exclusions)))


if __name__ == '__main__':
    main()
