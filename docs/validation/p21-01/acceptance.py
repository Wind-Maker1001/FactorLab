"""Read pinned local research versions through DataHub; emit bounded acceptance evidence."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'src'))
import pandas as pd
from factorlab.data.hub.hub import DataHub
from factorlab.data.hub.research import ResearchDataAdapter

VERSIONS = {
    'gate': 'df85bdfacc731debd7801fb89a2de1aa993bc35baffaffc71848fffc424590e8',
    'bitget': '8cb44525122304fc062cea330a971ef9be1262d8921e02aa8b78423b0c04084d',
    'sec': 'da1ced028e3f677838a1b519519f376abd1cd68788c5146e736de9a373a9f2ed',
}


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = {'versions': VERSIONS, 'window': '[2026-09-07,2026-12-06)', 'markets': {}}
    funding = {}
    for venue, symbol in [('gate', 'GATE__BTC_USDT'), ('bitget', 'BITGET__BTCUSDT')]:
        hub = DataHub({venue: ResearchDataAdapter(args.root / venue, VERSIONS[venue])})
        bars = hub.read(venue, 'hourly_bars', symbol=symbol, start='2026-09-07', end='2026-12-05').data
        rates = hub.read(venue, 'funding_rates', symbol=symbol, start='2026-09-07', end='2026-12-05').data
        grid = pd.date_range('2026-09-07', '2026-12-06', freq='h', inclusive='left', tz='UTC')
        report['markets'][venue] = {'bars': len(bars), 'missing_hours': len(grid.difference(bars.open_time)),
            'funding_events': len(rates), 'first_bar': str(bars.open_time.min()), 'last_bar': str(bars.open_time.max())}
        funding[venue] = rates.set_index('funding_time').funding_rate.astype(float)
    common = pd.concat(funding, axis=1).dropna()
    report['funding_comparison'] = {'common_settlements': len(common),
        'mean_gate_minus_bitget': float((common.gate - common.bitget).mean()),
        'interpretation': 'Observed settlement-rate comparison, not a tradable carry return.'}
    hub = DataHub({'sec': ResearchDataAdapter(args.root / 'sec', VERSIONS['sec'])})
    facts = hub.read('sec', 'financial_facts', security_id='40545', start='2006-01-01', end='2026-12-06').data
    report['sec'] = {'snapshot_rows': len(facts), 'original_evidenced_rows': int(facts.historical_evidence.sum()), 'cutoffs': {}}
    for cutoff in ['2009-11-02T21:05:47Z', '2009-11-02T21:05:48Z', '2009-11-06T16:58:11Z', '2009-11-06T16:58:12Z']:
        selected = hub.read('sec', 'financial_facts', security_id='40545', start='2006-01-01', end='2026-12-06', knowledge_as_of=cutoff).data
        report['sec']['cutoffs'][cutoff] = {'rows': len(selected), 'accessions': sorted(selected.accession.unique().tolist())}
    args.output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
