"""Run with an isolated installed-wheel Python, first without YAML, then with it."""
import argparse
import importlib.metadata
import importlib.util
import json
from pathlib import Path
import sys

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('phase', choices=('numeric', 'config'))
parser.add_argument('output', type=Path)
args = parser.parse_args()

import factorlab

package = Path(factorlab.__file__).resolve()
assert package.is_relative_to(Path(sys.prefix).resolve()), package
assert sys.prefix != sys.base_prefix
if args.phase == 'numeric':
    assert importlib.util.find_spec('yaml') is None
    try:
        importlib.metadata.version('PyYAML')
    except importlib.metadata.PackageNotFoundError:
        pass
    else:
        raise AssertionError('PyYAML installed in numeric-only environment')

import numpy as np
import pandas as pd
import scipy
import factorlab.config as config
from factorlab.config.inference import RobustnessError, RobustnessOptions
import factorlab.metrics as metrics
import factorlab.metrics.risk as risk
import factorlab.metrics.robustness as robustness

assert 'factorlab.config.loader' not in sys.modules
assert 'yaml' not in sys.modules
np.testing.assert_allclose(metrics.cumulative_return([.1, -.1]), -.01)
np.testing.assert_allclose(risk.annualized_volatility([.1, -.1], 2), .2)
options = RobustnessOptions(hac_lags=2, bootstrap_block_days=3,
    bootstrap_repetitions=100, min_valid_days=10, holding_days=1)
values = np.sin(np.arange(60)) * .01
result = robustness.mean_uncertainty(values, signal_dates=60, options=options)
assert result['status'] == result['bootstrap_status'] == 'OK'
np.testing.assert_allclose(result['mean'], values.mean())
assert np.isfinite(result['hac_standard_error'])
np.testing.assert_allclose(robustness.holm_adjust([.01, .03, .2]), [.03, .06, .2])
try:
    RobustnessOptions(hac_lags=0, holding_days=5)
except RobustnessError:
    pass
else:
    raise AssertionError('overlapping-holding constraint not enforced')

if args.phase == 'config':
    from factorlab.config import discover_repository_root, load_config, ResearchConfig
    from factorlab.config.loader import load_config as direct_load
    from factorlab.config.loader import discover_repository_root as direct_discover
    assert load_config is direct_load
    assert discover_repository_root is direct_discover
    namespace = {}
    exec('from factorlab.config import *', namespace)
    assert namespace['load_config'] is direct_load
    root = args.output.resolve().parent
    path = root / 'installed-config.json'
    document = {
        'project': {'name': 'optional-yaml-wheel'},
        'data': {'start': '2024-01-02', 'end': '2024-04-30', 'provider': 'akshare',
                 'benchmark': '000905.SH', 'adjustment': 'hfq', 'calendar_source': 'benchmark'},
        'universe': {'name': 'CSI500', 'index_symbol': '000905.SH', 'provider': 'baostock',
                     'point_in_time': True, 'expected_member_count': 500},
        'factors': ['REV1', 'MOM20'],
    }
    path.write_text(json.dumps(document), encoding='utf-8')
    loaded = load_config(path, repo_root=root)
    assert isinstance(loaded, ResearchConfig)
    assert loaded.project.name == 'optional-yaml-wheel'
    assert loaded.factors == ('REV1', 'MOM20')
    assert loaded.repo_root == root
    from factorlab.errors import ConfigurationError
    try:
        discover_repository_root()
    except ConfigurationError as exc:
        assert 'installed module' in str(exc)
    else:
        raise AssertionError('installed wheel incorrectly inferred a source checkout')
    document['factors'] = ['NOT_REGISTERED']
    path.write_text(json.dumps(document), encoding='utf-8')
    try:
        load_config(path, repo_root=root)
    except ConfigurationError as exc:
        assert 'unregistered' in str(exc)
    else:
        raise AssertionError('unknown factor configuration accepted')

report = dict(phase=args.phase, python=sys.version, package=str(package),
    versions={name: importlib.metadata.version(name) for name in ('factorlab', 'numpy', 'pandas', 'scipy')},
    yaml_installed=importlib.util.find_spec('yaml') is not None,
    loader_initialized='factorlab.config.loader' in sys.modules,
    cumulative_return=metrics.cumulative_return([.1, -.1]), inference=result,
    result='PASS')
args.output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
print(json.dumps(report))
