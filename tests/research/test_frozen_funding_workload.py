"""Frozen funding stress rebuilds causal intent from a completely bound version."""
import json
import numpy as np
import pandas as pd
import pytest

from factorlab.experiments.stress_workloads import run_strategy_stress, validate_inputs
from factorlab.research.data_versions import DataVersionStore


def prepare(tmp_path):
    raw = tmp_path/'raw'
    symbols = ['AAAUSDT', 'BBBUSDT', 'CCCUSDT']
    dates = pd.date_range('2024-01-01', periods=21*24, freq='h', tz='UTC')
    for i, symbol in enumerate(symbols):
        root = raw/symbol
        root.mkdir(parents=True)
        prices = 100 + 2*np.sin(np.arange(len(dates))/24+i)
        pd.DataFrame(dict(open_time=dates,open=prices,high=prices+1,low=prices-1,close=prices,
            volume=10000.,quote_volume=prices*10000,taker_buy_volume=5000.,
            taker_buy_quote_volume=prices*5000)).to_parquet(root/'bars_1h.parquet',index=False)
        pd.DataFrame(dict(funding_time=dates[::8],funding_rate=(i-1)*.0001,
            mark_price=prices[::8])).to_parquet(root/'funding.parquet',index=False)
        (root/'current_rules.json').write_text(json.dumps(dict(onboardDate=0,filters=[
            dict(filterType='LOT_SIZE',stepSize='.01',minQty='.01'),
            dict(filterType='MARKET_LOT_SIZE',stepSize='.01',minQty='.01'),
            dict(filterType='PRICE_FILTER',tickSize='.01'),
            dict(filterType='MIN_NOTIONAL',notional='1')])))
    (raw/'qualification_manifest.json').write_text(json.dumps(dict(symbols={s:dict(errors=[]) for s in symbols})))
    version = DataVersionStore(tmp_path/'data').update(raw)
    config = dict(universe=dict(min_history_hours=168,liquidity_hours=24,min_quote_volume=0,
        completeness_fraction=.99,max_assets=3),decision_hour_utc=23,minimum_assets=3,
        portfolio=dict(method='notional_neutral',k=1,gross=.5,rebalance_days=3,capital_usdt=1000,
            minimum_distinct_scores=2,all_zero_score_action='CASH',reserve_trigger=.1,reserve_restore=.2),
        execution=dict(fee_rate=.0005,slippage_bps=3,participation=.01))
    (tmp_path/'config.json').write_text(json.dumps(config))
    inputs = dict(definition=tmp_path/'definition.json',config=tmp_path/'config.json',
        marker=tmp_path/'data/versions'/(version['version_id']+'.json'))
    panel = dict(data='marker')
    for n, partition in enumerate(version['partitions'].values()):
        key = 'data_'+str(n)
        inputs[key] = tmp_path/'data'/partition['path']
        panel[key] = key
    strategy = dict(type='frozen_funding',panel=panel,data_version=version['version_id'],
        symbols=symbols,config='config',start='2024-01-10T00:00:00Z',end='2024-01-21T00:00:00Z',annualization=365)
    spec = dict(schema_version=1,qualification='CONDITIONAL_SYNTHETIC',
        study=dict(seed=19,workers=1,memory_mb=1024,repetitions=100,mean_block_length=2,
            scenarios=[dict(name='baseline',seed=19),dict(name='indicator',seed=19,
                components=[dict(kind='indicator_error',value=.1,unit='fraction')])]),
        strategies=dict(frozen=strategy))
    inputs['definition'].write_text(json.dumps(spec))
    return inputs, spec


def test_frozen_funding_recomputes_native_intent(tmp_path):
    inputs, spec = prepare(tmp_path)
    result = run_strategy_stress(inputs,tmp_path/'output')
    assert result['all_required_completed'], result['runs']
    assert all(row['metrics']['fill_count'] > 0 for row in result['runs'])
    assert len(result['primary_inference']) == 1
    key = next(k for k in spec['strategies']['frozen']['panel'] if k.startswith('data_'))
    del spec['strategies']['frozen']['panel'][key]
    inputs['definition'].write_text(json.dumps(spec))
    with pytest.raises(ValueError,match='partitions'):
        validate_inputs(inputs)
