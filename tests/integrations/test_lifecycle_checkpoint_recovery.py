"""Exact installed lifecycle source-pair qualification, without strategy execution."""
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path

import pytest

from examples.alpaca_long_short.strategy import PaperLifecycle
from factorlab.strategies.package import build_package, install_package
from factorlab.strategies.package_recovery import qualify_lifecycle_checkpoint_repair, LIFECYCLE_PACKAGE


def releases(tmp_path, extra=''):
    source = Path(__file__).resolve().parents[2] / 'examples/alpaca_long_short/strategy.py'
    corrected = source.read_text()
    original = corrected.replace(
        "                next_state['leveraged_sleeve_cash'] = str(event['allocation']['cash'])\n"
        "                official_cash = event['account'].get('cash')\n"
        "                next_state['official_cash'] = None if official_cash is None else str(official_cash)",
        "                next_state['leveraged_sleeve_cash'] = event['allocation']['cash']\n"
        "                next_state['official_cash'] = event['account'].get('cash')")
    declaration = asdict(PaperLifecycle('ec3132ce-9768-4c6f-a640-050119d464c4', '20').describe())
    requirements = {key: declaration[key] for key in ('capital', 'data', 'execution', 'schedule', 'state')}
    requirements['capital']['requested'] = '20'
    manifest = dict(account_id=declaration['account_id'], code_commit='17f0c3f41966943bb3a415d1e9a486e10066dfea',
        configuration=dict(account_id=declaration['account_id'], capital='20', symbol='F'),
        dependencies=[], entrypoint='strategy:PaperLifecycle', evidence={'offline': True},
        execution_mode='target_weights', files={'strategy.py': ''}, interface='FACTORLAB_DECISION_V2',
        market=declaration['market'], migration='wait_flat', requirements=requirements,
        schema_version=2, strategy_id='alpaca-paper-lifecycle', strategy_version='1', symbols=['F'])
    paths = []
    for name, text in [('old', original), ('new', corrected + extra)]:
        directory = tmp_path / name
        directory.mkdir()
        (directory / 'strategy.py').write_text(text, newline='\n')
        item = deepcopy(manifest)
        if name == 'new':
            item['code_commit'] = 'b' * 40
        built = build_package(directory, item, tmp_path / (name + '.zip'))
        path, _ = install_package(tmp_path / (name + '.zip'), tmp_path / 'releases')
        if name == 'old':
            assert built['package_id'] == LIFECYCLE_PACKAGE
        paths.append(path)
    return paths


def test_exact_lifecycle_cash_source_pair(tmp_path):
    old, new = releases(tmp_path)
    qualification = qualify_lifecycle_checkpoint_repair(old, new)
    assert qualification['previous'] == LIFECYCLE_PACKAGE
    with pytest.raises(ValueError, match='baseline'):
        qualify_lifecycle_checkpoint_repair(new, old)


def test_recovery_requires_configured_canonical_release(tmp_path):
    from tools.recover_p16_01_checkpoint import require_canonical_release
    old, new = releases(tmp_path)
    configuration = {'releases': str(new.parent)}
    assert require_canonical_release(configuration, new)['package_id'] == new.name
    external = tmp_path / 'external'
    import shutil
    shutil.copytree(new, external)
    with pytest.raises(ValueError, match='configured owner release'):
        require_canonical_release(configuration, external)
    other = tmp_path / 'other-releases'
    other.mkdir()
    with pytest.raises(ValueError, match='configured owner release'):
        require_canonical_release({'releases': str(other)}, new)


def test_lifecycle_recovery_rejects_additional_source_change(tmp_path):
    old, new = releases(tmp_path, '\n# additional source\n')
    with pytest.raises(ValueError, match='source pair'):
        qualify_lifecycle_checkpoint_repair(old, new)
