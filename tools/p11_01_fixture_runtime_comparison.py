"""Offline paired replay of unchanged installed packages using frozen market fixtures."""
import argparse
import json
from pathlib import Path
import sqlite3
import subprocess

from factorlab.trading.storage import dumps, decode


REPLAY = r'''
from datetime import datetime, timezone
from decimal import Decimal as D
import json
from pathlib import Path
import sys
import pandas as pd
from factorlab.strategies.loader import LoadedStrategy
from factorlab.strategies.protocol import decision_payload
from factorlab.trading.storage import dumps, decode
request = decode(json.loads(sys.stdin.read()))
strategy = LoadedStrategy.from_strategy_package(request['package'], trusted=True)
try:
    fixture = Path(request['fixture'])
    session = '2026-11-30'
    at = datetime(2026,11,30,14,35,tzinfo=timezone.utc)
    data = {symbol: pd.read_parquet(fixture / (symbol + '.parquet')).loc[:'2026-11-23'].iloc[-252:]
            for symbol in strategy.spec.symbols}
    days = next(iter(data.values())).index
    calendar = [dict(date=str(day.date()), open='09:30', close='16:00') for day in days]
    calendar.append(dict(date=session,open='09:30',close='16:00'))
    symbols = {}
    for symbol, frame in data.items():
        history = []
        for day, row in frame.iterrows():
            effective = datetime(day.year,day.month,day.day,21,tzinfo=timezone.utc)
            payload = dict(session=str(day.date()), adjusted_close=float(row['close']),
                           adjusted_volume=float(row['volume']))
            history.append(dict(source='OFFLINE_FROZEN_FIXTURE', observed_at=effective,
                                effective_at=effective, payload=payload))
        symbols[symbol] = dict(watermark='offline-fixture', observations={},
                               history=dict(closed_bar=history))
    benchmark = pd.read_parquet(fixture / 'benchmark.parquet').reindex(days)
    benchmark_history = []
    for day, row in benchmark.iterrows():
        effective = datetime(day.year,day.month,day.day,21,tzinfo=timezone.utc)
        benchmark_history.append(dict(observed_at=effective,effective_at=effective,
            payload=dict(session=str(day.date()),close=float(row['close']))))
    outputs = []
    for scenario, cash, factor, held in [('flat-small','50','1',False),
                                         ('held-split','1000','.5',True)]:
        holdings = {symbol: D(index if held else 0)
                    for index,symbol in enumerate(strategy.spec.symbols)}
        factors = dict.fromkeys(strategy.spec.symbols,D(factor))
        steps = dict.fromkeys(strategy.spec.symbols,D('.000000001'))
        native = dict(calendar=calendar,coverage_start=str(days[0].date()),
            coverage_end=session,session=session,raw_holdings=holdings,
            factors=factors,quantity_steps=steps)
        context = dict(native_v69=native,execution_session=session,calendar=calendar,
            coverage_start=str(days[0].date()),coverage_end=session,factors=factors,
            quantity_steps=steps,benchmark={'^SP500TR':dict(series_id='^SP500TR',
            history=benchmark_history)})
        event = dict(protocol='FACTORLAB_DECISION_V2',binding=request['binding'],
            event_id='offline-fixture:'+scenario,event_time=at,data_type='closed_bar',
            account={},allocation=dict(cash=D(cash),capital=D(cash),currency='USD',positions=holdings),
            symbols=symbols,context=context)
        decision = decision_payload(strategy.decide(event,{}))
        repeated = decision_payload(strategy.decide(event,decision['state']))
        outputs.append(dict(scenario=scenario,decision=decision,repeated=repeated))
    print(dumps(outputs))
finally:
    strategy.close()
'''


def compare(root, fixture, previous_python, replacement_python):
    results = []
    with sqlite3.connect((root / 'deployments.sqlite3').as_uri() + '?mode=ro', uri=True) as db:
        rows = db.execute('SELECT d.instance_id,d.active,r.binding FROM instance_deployment d '
                          'JOIN strategy_registry r USING(instance_id) WHERE d.active IS NOT NULL').fetchall()
        for owner, package, binding in rows:
            request = dumps(dict(package=str(root / 'strategy-releases' / package),
                fixture=str(fixture), binding=json.loads(binding)))
            outputs = [decode(json.loads(subprocess.check_output(
                [str(python), '-I', '-c', REPLAY], input=request, text=True, timeout=300)))
                for python in (previous_python, replacement_python)]
            if outputs[0] != outputs[1]:
                raise ValueError('offline paired decision/checkpoint mismatch: ' + owner)
            active = sum(bool(case['decision']['targets']) for case in outputs[0])
            if active != len(outputs[0]):
                raise ValueError('offline scenario did not exercise target construction: ' + owner)
            if any(case['repeated']['targets'] for case in outputs[0]):
                raise ValueError('repeated event produced another rebalance: ' + owner)
            results.append(dict(instance_id=owner,package_id=package,
                source='OFFLINE_FROZEN_FIXTURE',scenarios=len(outputs[0]),
                compared_decisions=2*len(outputs[0]),decisions_and_checkpoints_equal=True,
                nonempty_initial_decisions=active,repeated_rebalances=0,
                official_network_requests=0))
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',required=True,type=Path)
    parser.add_argument('--fixture',required=True,type=Path)
    parser.add_argument('--previous-python',required=True,type=Path)
    parser.add_argument('--replacement-python',required=True,type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.root,args.fixture,args.previous_python,args.replacement_python),indent=2))
