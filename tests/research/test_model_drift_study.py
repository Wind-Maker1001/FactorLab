import json

import pytest

from factorlab.research.model_drift.study import run_study


def evidence():
    train = [dict(date=f'2025-01-0{day}', symbol=symbol, x=day+i)
             for day in range(1,5) for i,symbol in enumerate(['A','B','C'])]
    current = [dict(date=f'2025-01-0{day}',symbol=symbol,x=day+i+10,
                    available_at=f'2025-01-0{day}T21:00:00Z')
               for day in range(5,8) for i,symbol in enumerate(['A','B','C'])]
    definition=dict(schema_version=1,qualification='HISTORICAL_REUSE_PSEUDO_OOS',
        protocol=dict(min_samples=4,window_days=3,alerts=dict(window_days=3,min_days=2,min_assets=2,persistence=1)),
        as_of='2025-01-07T22:00:00Z',feature_id='x-v1',data_id='training-v1',
        train_start='2025-01-01',train_end='2025-01-04',expected_assets=['A','B','C'],mode='diagnostic',
        model_identity=dict(model_id='ridge',version='1',artifact_id='bundle',preprocessor_id='state'))
    return definition,dict(schema_version=1,training=train,observations=current)


def test_real_diagnostic_and_incremental_restore_are_idempotent():
    definition,data=evidence()
    first=run_study(definition,data)
    assert first['study']['state']['dimensions']['covariate']['active']
    data['history']=first['study']['history']
    second=run_study(definition,data)
    assert first['study']['history']==second['study']['history']
    assert first['study']['state']==second['study']['state']
    json.dumps(second,allow_nan=False)
    assert second['prospective_observation_days_added']==0


def test_future_feature_publication_is_isolated():
    definition,data=evidence()
    first=run_study(definition,data)
    future=dict(date='2025-01-08',symbol='A',x=999,available_at='2025-01-08T21:00:00Z')
    data['observations'].append(future)
    second=run_study(definition,data)
    assert first['study']['drift']==second['study']['drift']
    assert first['study']['state']==second['study']['state']
    future['x']=-100000
    third=run_study(definition,data)
    assert second['study']['drift']==third['study']['drift']


def test_no_available_features_and_training_overlap():
    definition,data=evidence()
    for row in data['observations']:
        row['available_at']='2026-01-01T00:00:00Z'
    assert run_study(definition,data)['study']['status']=='INSUFFICIENT_DATA'
    definition,data=evidence()
    definition['train_end']='2025-01-05'
    with pytest.raises(ValueError,match='overlaps'):
        run_study(definition,data)


def test_empty_snapshot_preserves_active_history_and_model_binding():
    definition, data = evidence()
    first = run_study(definition, data)
    data['history'] = first['study']['history']
    for row in data['observations']:
        row['available_at'] = '2026-01-01T00:00:00Z'
    empty = run_study(definition, data)
    assert empty['study']['history'] == first['study']['history']
    assert empty['study']['state']['dimensions']['covariate']['active']
    definition['model_identity']['artifact_id'] = 'different'
    with pytest.raises(ValueError, match='reference'):
        run_study(definition, data)


def test_absent_whole_session_reduces_calendar_coverage():
    definition, data = evidence()
    definition['observation_calendar'] = ['2025-01-05', '2025-01-06', '2025-01-07']
    data['observations'] = [row for row in data['observations'] if row['date'] != '2025-01-06']
    result = run_study(definition, data)
    coverage = result['study']['drift']['universe']['daily_coverage']
    assert len(coverage) == 3
    assert coverage[1]['finite_coverage'] == 0
    assert result['study']['state']['dimensions']['data_quality']['active']


def test_history_cannot_change_reference_or_policy():
    definition,data=evidence()
    first=run_study(definition,data)
    data['history']=first['study']['history']
    definition['protocol']['alerts']['persistence']=2
    with pytest.raises(ValueError,match='policy'):
        run_study(definition,data)
