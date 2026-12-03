from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import pytest

from factorlab.strategies import package_recovery as recovery


@pytest.fixture
def pair(monkeypatch):
    corrected = (Path(__file__).resolve().parents[2] /
                 'src/factorlab/strategies/funding_carry_runtime.py').read_text().replace(
                     ",\n                      historical_nullable_bar_fields=['quote_volume']", '')
    original = corrected.replace(
        "warmup_batch_bars=24,\n                      required_bar_fields=['quote_volume'])",
        'warmup_batch_bars=24)')
    original = original.replace("                quote_volume = payload.get('quote_volume')\n", '')
    original = original.replace('None if quote_volume is None else float(quote_volume)',
                                "float(payload['quote_volume'])")
    original = original.replace("columns=['close', 'quote_volume']).astype(float).reindex(index)",
                                "columns=['close', 'quote_volume']).reindex(index)")
    assert tuple(sha256(text.encode()).hexdigest() for text in (original, corrected)) == recovery.FUNDING_CARRY_SOURCES
    old = dict(package_id=recovery.FUNDING_CARRY_PACKAGE, code_commit='a' * 40,
        configuration={'execution_budget_usdt': '1000'}, evidence={'frozen': True},
        files={'runtime.py': recovery.FUNDING_CARRY_SOURCES[0], 'strategy.py': 'frozen'},
        requirements={'data': {'warmup_bars': 1440}, 'state': {'version': '1'}})
    new = deepcopy(old)
    new.update(package_id='replacement', code_commit='b' * 40)
    new['files']['runtime.py'] = recovery.FUNDING_CARRY_SOURCES[1]
    new['requirements']['data']['required_bar_fields'] = ['quote_volume']
    sources = {'old': {'runtime.py': original, 'strategy.py': 'frozen research'},
               'new': {'runtime.py': corrected, 'strategy.py': 'frozen research'}}
    manifests = {'old': old, 'new': new}
    monkeypatch.setattr(recovery, 'load_package_sources', lambda path: (manifests[path], sources[path]))
    return manifests, sources


def test_turnover_verifier_admits_only_required_field_change(pair):
    manifests, sources = pair
    import json
    baseline = dict(package_id=manifests['old']['package_id'], code_commit='a' * 40,
        code_sha256=sha256(json.dumps(sources['old'], sort_keys=True).encode()).hexdigest(),
        spec={'data': {'history_limit': 1}}, runtime_sha256='unchanged')
    replacement = deepcopy(baseline)
    replacement.update(package_id='replacement', code_commit='b' * 40,
        code_sha256=sha256(json.dumps(sources['new'], sort_keys=True).encode()).hexdigest())
    replacement['spec']['data']['required_bar_fields'] = ['quote_volume']
    manifests['old'].update(strategy_id='funding', account_id='demo')
    manifests['new'].update(strategy_id='funding', account_id='demo')
    receipt, verify = recovery.funding_carry_recovery_verifier('old', 'new', baseline)
    binding = dict(strategy_id='funding', account_id='demo')
    verify(manifests['old'], manifests['new'], binding, replacement, receipt)
    replacement['spec']['data']['history_limit'] = 2
    with pytest.raises(ValueError, match='executor identity'):
        verify(manifests['old'], manifests['new'], binding, replacement, receipt)


@pytest.fixture
def nullable_pair(pair):
    manifests, sources = pair
    manifests['old'] = deepcopy(manifests['new'])
    manifests['old']['package_id'] = '1c3f1328a1aff8b16ba3f070f3eff7b1cc5ca2a4496eb01d9d1c84e12393da74'
    sources['old'] = deepcopy(sources['new'])
    sources['new']['runtime.py'] = (Path(__file__).resolve().parents[2] /
        'src/factorlab/strategies/funding_carry_runtime.py').read_text()
    manifests['new']['files']['runtime.py'] = sha256(sources['new']['runtime.py'].encode()).hexdigest()
    manifests['new']['requirements']['data']['historical_nullable_bar_fields'] = ['quote_volume']
    return pair


def test_nullable_history_qualification_retains_required_fields(nullable_pair):
    receipt = recovery.qualify_funding_carry_missing_turnover('old', 'new')
    assert receipt['kind'] == 'P16_04_HISTORICAL_NULL_TURNOVER'


@pytest.mark.parametrize('change', ['budget', 'required', 'research', 'runtime', 'warmup'])
def test_nullable_history_qualification_rejects_other_changes(nullable_pair, change):
    manifests, sources = nullable_pair
    new = manifests['new']
    if change == 'budget':
        new['configuration']['execution_budget_usdt'] = '10000'
    elif change == 'required':
        del new['requirements']['data']['required_bar_fields']
    elif change == 'research':
        sources['new']['strategy.py'] += '\n'
    elif change == 'runtime':
        sources['new']['runtime.py'] += '\n'
    else:
        new['requirements']['data']['warmup_bars'] = 1
    with pytest.raises(ValueError):
        recovery.qualify_funding_carry_missing_turnover('old', 'new')


def test_exact_turnover_repair_qualification(pair):
    receipt = recovery.qualify_funding_carry_missing_turnover('old', 'new')
    assert receipt['previous'] == recovery.FUNDING_CARRY_PACKAGE
    assert receipt['kind'] == 'P16_04_MISSING_QUOTE_TURNOVER'


@pytest.mark.parametrize('change', ['budget', 'warmup', 'state', 'evidence', 'research', 'runtime', 'bytes', 'baseline'])
def test_turnover_recovery_rejects_other_changes(pair, change):
    manifests, sources = pair
    new = manifests['new']
    if change == 'budget':
        new['configuration']['execution_budget_usdt'] = '10000'
    elif change == 'warmup':
        new['requirements']['data']['warmup_bars'] = 1
    elif change == 'state':
        new['requirements']['state']['version'] = '2'
    elif change == 'evidence':
        new['evidence']['frozen'] = False
    elif change == 'research':
        sources['new']['strategy.py'] += '\n'
    elif change == 'runtime':
        sources['new']['runtime.py'] += '\n'
    elif change == 'bytes':
        new['files']['strategy.py'] = 'different'
    else:
        manifests['old']['package_id'] = 'other'
    with pytest.raises(ValueError):
        recovery.qualify_funding_carry_missing_turnover('old', 'new')
