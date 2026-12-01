from pathlib import Path

import numpy as np
import pytest

from factorlab.research.external_validation.monte_carlo import (
    _fit_joint_model_params, _worker_simulate_chunk,
)
from factorlab.research.external_validation.tier2_parallel import (
    Tier2StudyPool, load_calibration, stage_calibration, _INPUTS,
)


def calibration(seed=17, include_sndk=False):
    rng = np.random.default_rng(seed)
    d = 9 if include_sndk else 8
    history = dict(returns=rng.normal(.0002, .01, (400, d)),
        open_gap=rng.normal(0, .002, (400, d-1)),
        vol_ratio=rng.uniform(.5, 1.5, (400, d-1)), assets=list(range(d)))
    warmup = 100*np.cumprod(1+rng.normal(.0002, .01, (252, 8)), axis=0)
    if not include_sndk:
        warmup[:, 1] = np.nan
    return dict(params=_fit_joint_model_params(history), warmup_close=warmup,
        warmup_open=warmup*.999, warmup_vol=np.full((252, 8), 1e7),
        warmup_sp=np.linspace(100, 120, 252), vol_medians=np.full(8, 1e7),
        include_sndk=include_sndk)


def test_mapped_bundle_preserves_all_generator_inputs_and_is_readonly(tmp_path):
    data = calibration()
    root = tmp_path/'data'
    stage_calibration(root, data)
    loaded = load_calibration(root)
    assert loaded is load_calibration(root)
    for key in ('warmup_close', 'warmup_open', 'warmup_vol', 'warmup_sp', 'vol_medians'):
        np.testing.assert_equal(loaded[key], data[key])
        assert not loaded[key].flags.writeable
    for key, value in data['params'].items():
        np.testing.assert_equal(loaded['params'][key], value)
    _INPUTS.pop(str(root))


@pytest.mark.parametrize('include_sndk', [False, True])
def test_spawn_path_order_and_cached_window_cost_isolation(include_sndk, monkeypatch):
    from factorlab.research.external_validation import tier2_parallel
    original_wait = tier2_parallel.wait
    observed = []

    def bounded_wait(futures, **kwargs):
        observed.append(len(futures))
        assert len(futures) <= 4
        return original_wait(futures, **kwargs)

    monkeypatch.setattr(tier2_parallel, 'wait', bounded_wait)
    first, second = calibration(include_sndk=include_sndk), calibration(28, include_sndk)
    with Tier2StudyPool(2, {'first': first, 'second': second}) as study:
        root = Path(study.directory.name)
        for window, data, model, seed, fee, chunk in (
            ('first', first, 'sync_mbb', 1729, .001, 2),
            ('second', second, 'student_t_garch', 43, .003, 1),
            ('first', first, 'regime_cond_bootstrap', 1729, .001, 1),
            ('first', first, 'corr_gbm', 1729, .001, 2),
        ):
            task = dict(data, model=model, seed=seed, horizon=12, fee_rate=fee,
                slippage_bps=10., volume_cap_ratio=.0002, path_ids=range(5))
            expected = _worker_simulate_chunk(task)
            actual = study.run(window, model, 5, seed, horizon=12, fee_rate=fee,
                slippage_bps=10., volume_cap_ratio=.0002, chunk_size=chunk)
            np.testing.assert_equal(actual, expected)
    assert max(observed) == 4
    assert not root.exists()


def test_complete_study_matches_serial_paths_and_statistics(monkeypatch):
    from dataclasses import replace
    from factorlab.research.external_validation.config import ExternalValidationConfig
    from factorlab.research.external_validation.monte_carlo import run_tier2_dynamic_strategy_mc
    from factorlab.research.external_validation import tier2_parallel

    data = calibration()
    params = data['params']
    calib = dict(data, returns=params['ret_hist'], open_gap=params['open_gap_hist'],
        vol_ratio=params['vol_ratio_hist'], assets=params['assets'],
        vol_median={}, n_obs=len(params['ret_hist']))
    base = ExternalValidationConfig()
    config = replace(base, monte_carlo=replace(base.monte_carlo, tier2_path_scales=(4, 8),
        tier2_max_scale=10, seeds=(17, 29), models=('regime_cond_bootstrap',),
        bootstrap_resamples=20, max_workers=2, horizon_days=12))
    actual = run_tier2_dynamic_strategy_mc(config, {'history_20y': calib})

    class SerialStudy:
        def __init__(self, workers, calibrations):
            self.calibrations = calibrations
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def run(self, calibration, model, n_paths, seed, **kwargs):
            return _worker_simulate_chunk(dict(self.calibrations[calibration], model=model,
                path_ids=range(n_paths), seed=seed, **kwargs))

    monkeypatch.setattr(tier2_parallel, 'Tier2StudyPool', SerialStudy)
    expected = run_tier2_dynamic_strategy_mc(config, {'history_20y': calib})

    def financial(value):
        if isinstance(value, dict):
            return {k: financial(v) for k, v in value.items()
                    if k != 'resources' and not k.endswith('seconds')}
        if isinstance(value, list):
            return [financial(v) for v in value]
        return value
    np.testing.assert_equal(financial(actual), financial(expected))
    assert len(actual['convergence_rows']) == 8
    assert actual['expanded_10k_check']['n_paths'] == 10
    assert len(actual['execution_stress_mc_rows']) == 4


def test_pool_cleans_files_after_worker_failure():
    with pytest.raises(ValueError, match='Unknown joint MC model'):
        with Tier2StudyPool(1, {'first': calibration()}) as study:
            root = Path(study.directory.name)
            study.run('first', 'invalid', 1, 0, horizon=12)
    assert not root.exists()
