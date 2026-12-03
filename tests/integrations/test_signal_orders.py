"""Frozen order-policy behavior on independent synthetic inputs."""
import pytest

from factorlab.strategies.signal_orders import target_weights_to_orders


def convert(weight=0, held=10, price=10, volume=1000, **policy):
    return target_weights_to_orders(target_weights={'A': weight}, symbols=['A'],
        close={'A': price}, volume={'A': volume}, quantities={'A': held}, nav=1000, **policy)


def test_zero_target_is_volume_limited_not_unconditional_flatten():
    assert convert() == [dict(ticker='A', direction='SELL', amount=1.0)]
    assert convert(volume=100000)[0]['amount'] == 10
    assert convert(held=-10)[0]['direction'] == 'BUY'


def test_parent_policy_not_sleeve_label_controls_positive_band():
    assert convert(weight=.11, volume=100000, factory_version=208)
    assert convert(weight=.11, volume=100000, factory_version=212) == []
    assert convert(weight=0, factory_version=212)


def test_invalid_quote_precedes_zero_target():
    with pytest.raises(ValueError, match='invalid quote'):
        convert(price=float('nan'))
    assert convert(held=0, price=float('nan')) == []
    with pytest.raises(ValueError, match='invalid quote'):
        convert(volume=0)


def test_nondecision_does_not_inspect_quotes():
    assert target_weights_to_orders(target_weights=None, symbols=['A'], close={},
        volume={}, quantities={}, nav=0) == []


def test_original_order_and_signed_targets():
    orders = target_weights_to_orders(target_weights={'Z': -.2, 'A': .1},
        symbols=['Z', 'A'], close={'Z': 10, 'A': 10}, volume={'Z': 1e6, 'A': 1e6},
        quantities={'Z': 0, 'A': 0}, nav=1000)
    assert orders == [dict(ticker='Z', direction='SELL', amount=20),
                      dict(ticker='A', direction='BUY', amount=10)]
