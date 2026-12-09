"""Metric contracts must not initialize the optional YAML configuration loader."""
from pathlib import Path
import subprocess
import sys


def test_metrics_and_inference_do_not_initialize_yaml_loader():
    source = Path(__file__).resolve().parents[2] / 'src'
    script = '''
import sys
sys.path.insert(0, sys.argv[1])
sys.modules['yaml'] = None
import numpy as np
import factorlab.config as config
from factorlab.config.inference import RobustnessOptions
import factorlab.metrics as metrics
import factorlab.metrics.risk as risk
import factorlab.metrics.robustness as robustness
assert 'factorlab.config.loader' not in sys.modules
assert {'load_config', 'discover_repository_root'} <= set(dir(config))
assert {'load_config', 'discover_repository_root'} <= set(config.__all__)
np.testing.assert_allclose(metrics.cumulative_return([.1, -.1]), -.01)
np.testing.assert_allclose(risk.annualized_volatility([.1, -.1], 2), .2)
options = RobustnessOptions(hac_lags=2, bootstrap_block_days=3,
    bootstrap_repetitions=100, min_valid_days=10, holding_days=1)
result = robustness.mean_uncertainty(np.sin(np.arange(60)) * .01,
    signal_dates=60, options=options)
assert result['status'] == result['bootstrap_status'] == 'OK'
try:
    config.not_an_export
except AttributeError:
    pass
else:
    raise AssertionError('unknown configuration attribute was accepted')
assert 'factorlab.config.loader' not in sys.modules
'''
    subprocess.run([sys.executable, '-I', '-c', script, str(source)], check=True,
                   capture_output=True, text=True)


def test_lazy_configuration_exports_preserve_loader_functions():
    import factorlab.config as config
    from factorlab.config import discover_repository_root, load_config
    from factorlab.config.loader import discover_repository_root as direct_discover
    from factorlab.config.loader import load_config as direct_load
    from factorlab.config.models import ResearchConfig

    assert load_config is direct_load
    assert discover_repository_root is direct_discover
    assert config.ResearchConfig is ResearchConfig
    namespace = {}
    exec('from factorlab.config import *', namespace)
    assert namespace['load_config'] is direct_load
    assert namespace['discover_repository_root'] is direct_discover
