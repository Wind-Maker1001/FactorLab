"""The composite uses the existing source closure and one selected V2 runtime."""
from copy import deepcopy
import json
import zipfile

import pytest

from factorlab.strategies.signal_package import build_signal_package
from factorlab.strategies.portfolio_configuration import portfolio_configurations
from test_signal_runtime import fixture


def test_portfolio_package_selects_public_runtime_without_importing_private_code(tmp_path):
    old, _ = fixture()
    cfg = deepcopy(old.configuration)
    cfg['portfolio'] = portfolio_configurations(
        sleeves={'one': dict(version='one', signal_parameters={}, order_conversion={})},
        symbols=cfg['trade_symbols'], account_policy={'leveraged_symbol': 'OLD'},
        target_limits={'leveraged_symbol': 'OLD'})['expanded_equal']
    cfg['order_conversion'] = {'factory_version': 208}
    private = tmp_path / 'private'
    private.mkdir()
    (private / 'entry.py').write_text('raise RuntimeError("must not import during build")\n')
    parameters = dict(private_source=private, source_files=['entry.py'], signal_module='entry',
                      signal_function='SleeveSignal', configuration=cfg, account_id='test', capital='300000',
                      code_commit='a' * 40, destination=tmp_path / 'portfolio.zip', evidence={'synthetic': True})
    manifest = build_signal_package(**parameters, runtime='portfolio')
    with zipfile.ZipFile(parameters['destination']) as archive:
        entry = archive.read('strategy.py').decode()
        assert 'class Strategy(PortfolioSignalStrategy)' in entry
        assert 'portfolio_signal_runtime import PortfolioSignalStrategy' in entry
        assert archive.read('private_signal/entry.py').startswith(b'raise RuntimeError')
    assert manifest['requirements']['schedule']['event'] == 'session_open'
    assert manifest['execution_mode'] == 'quantity_deltas'
    with pytest.raises(ValueError, match='runtime'):
        build_signal_package(**parameters, runtime='arbitrary.import')


def test_variant_parameters_are_independent_and_pool_selection_is_explicit():
    original = {'one': dict(version='one', signal_parameters={'case': 'normal'}, order_conversion={})}
    configurations = portfolio_configurations(sleeves=original, symbols=['TQQQ'])
    assert configurations['native_pools_dynamic']['sleeves']['one']['signal_parameters']['pool_mode'] == 'native_pools'
    assert configurations['expanded_equal']['method'] == 'equal'
    configurations['native_pools_dynamic']['sleeves']['one']['signal_parameters']['case'] = 'stress'
    assert configurations['expanded_dynamic']['sleeves']['one']['signal_parameters']['case'] == 'normal'
    assert 'pool_mode' not in original['one']['signal_parameters']


def test_build_plan_composes_four_releases_and_rejects_different_inputs(tmp_path):
    from factorlab.strategies.portfolio_package import build_portfolio_packages

    old, _ = fixture()
    private = tmp_path / 'private'
    private.mkdir()
    (private / 'entry.py').write_text('raise RuntimeError("build must not import")\n')
    recipes = []
    for sleeve in ('one', 'two', 'three', 'four'):
        cfg = dict(deepcopy(old.configuration), branch=sleeve, version=sleeve,
                   signal_parameters={'case': 'normal'}, order_conversion={'factory_version': 208})
        recipes.append(dict(private_source='private', source_files=['entry.py'], signal_module='entry',
                            signal_function='SleeveSignal', configuration=cfg, account_id='test', capital='300000',
                            code_commit='a' * 40, destination=sleeve + '.zip', evidence={'synthetic': True}))
    plan = tmp_path / 'sleeves.json'
    plan.write_text(json.dumps(recipes))
    output = tmp_path / 'portfolio.json'
    manifests = build_portfolio_packages(sleeve_plan=plan, destination=tmp_path / 'releases',
                                         configuration_output=output)
    built = json.loads(output.read_text())
    assert len({m['package_id'] for m in manifests}) == 4
    for recipe in built:
        assert recipe['runtime'] == 'portfolio'
        assert list(recipe['configuration']['portfolio']['sleeves']) == ['one', 'two', 'three', 'four']
        with zipfile.ZipFile(recipe['destination']) as archive:
            assert b'PortfolioSignalStrategy' in archive.read('strategy.py')
    recipes[-1]['configuration']['history_limit'] += 1
    plan.write_text(json.dumps(recipes))
    with pytest.raises(ValueError, match='shared causal input'):
        build_portfolio_packages(sleeve_plan=plan, destination=tmp_path / 'rejected',
                                 configuration_output=output)
