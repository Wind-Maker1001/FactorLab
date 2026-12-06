from copy import deepcopy

import pytest

from factorlab.forward.prospective import (
    IDENTITIES, RULES, SCHEMA, load_contract, qualify_evidence, save_contract, validate_contract,
)


def contract():
    return dict(schema=SCHEMA, protocol_id='research', version='1',
        **{name: name + '-frozen' for name in IDENTITIES},
        frozen_at='2026-12-05T00:00:00Z', activated_at='2026-12-06T00:00:00Z',
        observation_end='2027-01-01T00:00:00Z', model_valid_until='2027-01-01T00:00:00Z',
        prediction_valid_until='2026-12-08T00:00:00Z',
        data_sources=[dict(source_id='feed', version='v1', availability_rule='actual receipt')],
        universe=['A', 'B'], benchmarks=['equal_weight'], capital=dict(amount=10000, currency='USD'),
        execution=dict(mode='SHADOW'), label_maturity=dict(exit='two sessions', availability='actual receipt'),
        evaluation=dict(mode='DESCRIPTIVE_ONLY', test_family=None, minimum_observations=5,
                        window='daily', endpoints=['IC', 'RankIC']),
        rules={name: 'retain evidence' for name in RULES})


def evidence():
    return dict(kind='NATURAL_INCREMENT', **{name: name + '-frozen' for name in IDENTITIES},
        source_available_at='2026-12-06T01:00:00Z', generated_at='2026-12-06T02:00:00Z',
        published_at='2026-12-06T02:01:00Z', decision_at='2026-12-06T03:00:00Z',
        entry_at='2026-12-06T04:00:00Z')


def test_freeze_is_immutable_and_versions_coexist(tmp_path):
    frozen = contract()
    first = tmp_path / 'v1.json'
    assert save_contract(first, frozen) == save_contract(first, frozen)
    changed = deepcopy(frozen)
    changed['version'] = '2'
    with pytest.raises(ValueError, match='cannot be overwritten'):
        save_contract(first, changed)
    save_contract(tmp_path / 'v2.json', changed)
    assert load_contract(first) == frozen


@pytest.mark.parametrize('field,value', [
    ('published_at', '2026-12-06T05:00:00Z'),
    ('source_available_at', '2026-12-06T03:00:00Z'),
    ('published_at', None), ('artifact_id', 'different'),
    ('entry_at', '2026-12-09T00:00:00Z'),
    ('entry_at', '2026-12-08T00:00:00Z'),
    ('generated_at', '2026-12-04T02:00:00Z'),
])
def test_bad_clocks_and_identity_never_qualify(field, value):
    item = evidence()
    item[field] = value
    assert not qualify_evidence(contract(), item)['independent']


def test_history_cannot_be_promoted_by_new_clock():
    item = evidence()
    item['kind'] = 'FROZEN_HISTORICAL_REPLAY'
    assert not qualify_evidence(contract(), item)['independent']
    assert qualify_evidence(contract(), evidence())['independent']


def test_prefreeze_prediction_does_not_qualify_with_future_decision():
    item = evidence()
    item.update(source_available_at='2026-12-04T01:00:00Z',
                generated_at='2026-12-04T02:00:00Z', published_at='2026-12-04T03:00:00Z')
    result = qualify_evidence(contract(), item)
    assert 'PREDICTION_PRECEDES_FROZEN_ACTIVATION' in result['reasons']
    assert not result['independent']


def test_descriptive_contract_does_not_invent_financial_family():
    frozen = contract()
    frozen['evaluation']['test_family'] = ['return > 0']
    with pytest.raises(ValueError, match='formal test family'):
        validate_contract(frozen)
