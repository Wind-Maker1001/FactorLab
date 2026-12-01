"""Exact real-input differentials against a frozen financial source revision."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import types

for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[name] = '1'
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

import pandas as pd
from pandas.testing import assert_frame_equal, assert_series_equal

from factorlab.research import alpha_discovery, cross_sectional_factors, multi_mechanism_signals
from factorlab.research.cross_sectional_data import load_public_panel, eligibility, settled_funding


def reference(revision, name):
    path = 'src/factorlab/research/' + name + '.py'
    source = subprocess.check_output(['git', 'show', revision + ':' + path])
    module = types.ModuleType('frozen_' + name)
    module.__package__ = 'factorlab.research'
    exec(compile(source, path, 'exec'), module.__dict__)
    return module, sha256(source).hexdigest()


def compare(actual, expected):
    assert actual.keys() == expected.keys()
    for key in expected:
        assert_frame_equal(actual[key], expected[key], check_exact=True, obj=key)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--baseline', default='345dde2')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    settings = json.loads(args.config.read_text())
    args.output.mkdir(parents=True, exist_ok=False)
    panel = load_public_panel(args.data, version=settings['version'])
    eligible = eligibility(panel, **settings['universe'])
    old, factor_source = reference(args.baseline, 'cross_sectional_factors')
    expected = old.factors(panel, eligible, old.definitions())
    actual = cross_sectional_factors.factors(panel, eligible, cross_sectional_factors.definitions())
    compare(actual, expected)
    factor_count = len(actual)
    del expected, actual
    close = panel.field('close').reindex(columns=settings['signal_assets'])
    close = close.loc[(close.index >= pd.Timestamp(settings['signal_start'])) &
                      (close.index < pd.Timestamp(settings['signal_end']))]
    known, _ = settled_funding(panel, close.index)
    known = known.reindex_like(close)
    old, signal_source = reference(args.baseline, 'multi_mechanism_signals')
    expected = old.target_weights_batch(close, old.candidates(), known)
    actual = multi_mechanism_signals.target_weights_batch(close, multi_mechanism_signals.candidates(), known)
    compare(actual, expected)
    candidate_count = len(actual)
    del expected, actual
    old, alpha_source = reference(args.baseline, 'alpha_discovery')
    expected = old.mechanism_scores(panel, eligible)
    actual = alpha_discovery.mechanism_scores(panel, eligible)
    compare(actual[0], expected[0])
    for before, after in zip(expected[1:], actual[1:]):
        if isinstance(before, pd.DataFrame):
            assert_frame_equal(before, after, check_exact=True)
        else:
            assert_series_equal(before, after, check_exact=True)
    result = dict(baseline=args.baseline, dataset_version=settings['version'],
                  factor_count=factor_count, candidate_count=candidate_count,
                  alpha_score_count=len(actual[0]), exact_equal=True,
                  python=sys.version, pandas=pd.__version__,
                  source_sha256=dict(factors=factor_source, signals=signal_source, alpha=alpha_source))
    (args.output / 'differential.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
