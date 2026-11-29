import pandas as pd
import pytest

from factorlab.research.multi_mechanism import walk_forward_dates, known_funding, run_registered
from factorlab.experiments.research_selection import select_task


def test_utc_folds_have_purge_embargo_and_disjoint_test():
    config=dict(initial_train_days=365,validation_days=90,test_days=60,step_days=60,purge_days=7,embargo_days=2)
    folds=walk_forward_dates('2023-01-01T00:00Z','2026-01-01T00:00Z',config)
    first=folds[0]
    assert pd.Timestamp(first['validation'][0])-pd.Timestamp(first['train'][1])==pd.Timedelta(days=7)
    assert pd.Timestamp(first['test'][0])-pd.Timestamp(first['validation'][1])==pd.Timedelta(days=2)
    assert folds[0]['test'][1]==folds[1]['test'][0]
    assert pd.Timestamp(folds[-1]['test'][1])<=pd.Timestamp('2026-01-01T00:00Z')


def test_funding_never_backfills_a_future_publication():
    dates=pd.date_range('2024-01-01',periods=5,freq='h',tz='UTC')
    close=pd.DataFrame({'BTCUSDT':[10.]*5},index=dates)
    events={'BTCUSDT':pd.DataFrame({'timestamp':[dates[2]],'rate':[.01],'mark':[10.]})}
    observed=known_funding(close,events)
    assert observed.iloc[:3].isna().all().all()
    assert observed.iloc[3,0]==.01


def test_paper_task_does_not_allocate_an_accelerator():
    task=dict(entry='multi_mechanism',parameters={'stage':'history'},device='auto',memory_budget_mb=2048,
              gpu_memory_limit_mb=None,timeout_seconds=30)
    resources={'host_available_bytes':8*1024**3,'gpus':[]}
    assert select_task(task,resources)['device']=='cpu'
    with pytest.raises(ValueError,match='CPU-only'):
        select_task(dict(task,device='colab'),resources)


def test_registered_campaign_records_failures_and_never_promotes_reused_data(tmp_path):
    import json
    import numpy as np
    from factorlab.dataset.identity import file_hash
    from factorlab.research.multi_mechanism_signals import candidates, controls
    dates=pd.date_range('2024-01-01',periods=24*35,freq='h',tz='UTC')
    prices=100+np.sin(np.arange(len(dates))/24)*2+np.arange(len(dates))*.01
    values=np.column_stack([prices,prices+1,prices-1,prices,np.full(len(dates),10000)])
    data=tmp_path/'data.npz'
    np.savez(data,timestamps=dates.asi8,bars_BTCUSDT=values,bars_ETHUSDT=values*1.1,
             funding_BTCUSDT=np.empty((0,3)),funding_ETHUSDT=np.empty((0,3)))
    rule=dict(stepSize='.001',minQty='.001',minNotional='5',tickSize='.01')
    case=dict(id='base',fee_multiplier=1,slippage_multiplier=1,capacity_multiplier=1,fill_ratio=1,delay_bars=0)
    definition=dict(status='FROZEN',study_id='synthetic',symbols=['BTCUSDT','ETHUSDT'],
        data_sha256=file_hash(data),rules={'BTCUSDT':rule,'ETHUSDT':rule},initial_capital_usdt=10000,
        candidate_registry=candidates()[:2],controls=controls(),rebalance_hours=24,
        selection_policy=dict(resamples=100,max_finalists=2),family_size=12,
        walk_forward={'test':'synthetic'},execution=dict(fee_rate=.0005,slippage_bps=3,
            participation=.01,historical_rules_status='SYNTHETIC'),cost_cases=[case],
        folds=[dict(id='fold-01',train=['2024-01-01T00:00Z','2024-01-10T00:00Z'],
            validation=['2024-01-10T00:00Z','2024-01-20T00:00Z'],
            test=['2024-01-22T00:00Z','2024-02-05T00:00Z'])])
    config=tmp_path/'definition.json'; config.write_text(json.dumps(definition))
    output=tmp_path/'output';output.mkdir()
    result=run_registered(config,data,output,stage='history',device='cpu',commit='a'*40)
    assert result['completed_test_cells']==4
    assert result['failed_cells']==0
    assert result['status']=='INCONCLUSIVE'
    decision=json.loads((output/'champion-cash-comparison.json').read_text())
    assert not decision['promoted']
    assert all('oos_window_not_fresh_unconsumed' in d['reasons'] for d in decision['decisions'])
    assert (output/'generalization.csv').is_file()
