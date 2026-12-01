"""Describe funding, price exposure and financing sensitivity of saved basis accounts."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
import numpy as np
import pandas as pd
from factorlab.research.automatic import write_json


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--results',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    rows=[]
    for window in ('research','validation','test'):
        for variant in ('candidate','funding_only','basis_only'):
            task=a.results/(window+'--basis--'+variant)
            for i,case in enumerate(('base','double_cost','execution_stress')):
                c=task/'captures'/str(i)
                f=pd.read_csv(c/'fills.csv')
                inventory={}
                maximum=0.
                for r in f.to_dict('records'):
                    inventory[r['symbol']]=inventory.get(r['symbol'],0)+r['quantity']*(1 if r['side']=='BUY' else -1)
                    asset=r['symbol'].split(':',1)[1]
                    mismatch=inventory.get('spot:'+asset,0)+inventory.get('perp:'+asset,0)
                    maximum=max(maximum,abs(mismatch*r['price']))
                audit=json.loads((c/'independent-audit.json').read_text())
                terminal=json.loads((c/'terminal.json').read_text())
                daily=pd.read_csv(c/'daily.csv')
                attribution=audit['side_attribution']
                pnl=sum(x['realized'] for x in attribution.values())
                days=len(daily)
                opportunity={str(rate):10000*((1+rate)**(days/365)-1) for rate in (0.,.03,.05)}
                rows.append(dict(window=window,variant=variant,case=case,
                    actual_funding_usdt=terminal['funding'],fees_usdt=terminal['fees'],
                    realized_price_pnl_usdt=pnl,net_pnl_usdt=terminal['equity']-10000,
                    fully_flat=not audit['residuals'],wallets=terminal['wallets'],
                    maximum_after_fill_asset_mismatch_notional_usdt=maximum,
                    mismatch_measure='SEQUENTIAL_FILL_EVENT_NOT_SIMULTANEOUS_EXECUTION_GUARANTEE',
                    mean_gross=float(daily.gross.mean()),mean_signed_net=float(daily.net.mean()),
                    opportunity_cost_usdt_by_external_cash_hurdle=opportunity,
                    opportunity_cost_status='SENSITIVITY_NOT_OBSERVED_FINANCING_CHARGE',
                    borrowing_cost_usdt=0,borrowing_policy='NO_BORROWING_OR_TRANSFERS',
                    side_attribution=attribution))
    write_json(a.output,dict(accounts=rows,automatic_promotion=False))


if __name__=='__main__':
    main()
