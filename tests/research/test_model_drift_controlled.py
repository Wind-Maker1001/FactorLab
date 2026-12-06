from factorlab.research.model_drift.controlled import controlled_study, SCENARIOS


def test_reproducible_known_mechanism_experiment_retains_all_cases():
    protocol=dict(synthetic=dict(seed=2104,replications=1,train_days=20,observation_days=25,
        assets=4,change_day=10,evaluation_every=5,window_days=10,min_samples=8))
    first=controlled_study(protocol)
    assert len(first['runs'])==len(SCENARIOS)
    assert first==controlled_study(protocol)
    costs=next(row for row in first['runs'] if row['scenario']=='execution_cost')
    reversal=next(row for row in first['runs'] if row['scenario']=='relationship_reversal')
    control=next(row for row in first['runs'] if row['scenario']=='control')
    # Distribution inputs are identical in these scenarios; no synthetic causal
    # attribution of relationships or costs to unchanged covariates.
    assert [r['dimensions'] for r in costs['checks']]==[r['dimensions'] for r in control['checks']]
    assert all(('covariate' in r['dimensions'])==('covariate' in c['dimensions'])
               for r,c in zip(reversal['checks'],control['checks']))
    assert 'known_cost_evidence' in costs['detections']
