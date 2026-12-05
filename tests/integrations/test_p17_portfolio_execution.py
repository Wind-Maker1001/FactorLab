"""Composite-to-public-executor contracts with controlled signals and broker IO."""
from copy import deepcopy
from decimal import Decimal as D

import pytest

from factorlab.strategies.portfolio_configuration import portfolio_configurations
from factorlab.strategies.portfolio_signal_runtime import PortfolioSignalStrategy
from factorlab.trading.portfolio_execution import PortfolioExecutor, PortfolioStore
from test_alpaca_signed_execution import NOW, decision, run, setup_engine
from test_signal_runtime import fixture


@pytest.mark.parametrize('variant', ['expanded_equal', 'expanded_dynamic'])
@pytest.mark.parametrize('power', [D(20000), D(1)])
def test_four_sleeve_net_raw_order_uses_public_account_risk_and_recovery(
        tmp_path, monkeypatch, variant, power):
    source, event = fixture()
    cfg = deepcopy(source.configuration)
    cfg['symbol_mapping']['OLD'] = 'SPY'
    cfg.update(order_conversion={'factory_version': 208}, raw_quantity_step='1')
    cfg['execution']['fractional_quantities'] = False
    weights = {'v11900': .5, 'k11709': .25, 'z7780': -.25, 'd12086': 0.}
    sleeves = {version: dict(version=version, signal_parameters={},
                            order_conversion={'factory_version': 208}) for version in weights}
    cfg['portfolio'] = portfolio_configurations(
        sleeves=sleeves, symbols=['OLD'], account_policy={'leveraged_symbol': 'OLD'},
        target_limits={'leveraged_symbol': 'OLD'})[variant]
    runtime = PortfolioSignalStrategy('paper', '1000', cfg, 'unused')
    event['symbols']['SPY'] = event['symbols'].pop('NEW')
    event['context']['factors'] = {'SPY': '.5'}
    event['allocation'].update(cash='1000', positions={'SPY': '0'})
    for bar in event['symbols']['SPY']['history']['closed_bar']:
        bar['payload'].update(adjusted_close=5, adjusted_open=5, adjusted_volume=1000000)

    class ControlledSleeve:
        def __init__(self, version, *args, **kwargs):
            self.version = version

        def calculate(self, cutoff, execution, quantities, nav, peak, margin_call, state):
            assert nav == 300000
            assert quantities == {'OLD': 0.}
            return dict(target_weights={'OLD': weights[self.version]}, state={'version': self.version},
                        signal_time=cutoff.isoformat(), target_execution_time=execution.isoformat())

    monkeypatch.setattr(runtime, '_signal', lambda: ControlledSleeve)
    composite = runtime.decide(event, {})
    # Net 0.125 * 1000 / adjusted price 5, factor 0.5, then integer truncation.
    assert composite.targets == {'SPY': D(12)}
    private = deepcopy(composite.state['checkpoint']['portfolio'])
    assert len(private['sleeves']) == 4
    assert {s['account']['cash'] for s in private['sleeves'].values()} == {300000}
    assert {s['checkpoint']['version'] for s in private['sleeves'].values()} == set(weights)

    broker, store, executor = setup_engine(tmp_path)
    try:
        broker.power = power
        identity = decision(executor, composite.targets, kind='quantity_deltas')
        outcome = run(executor, identity)
        if power == 1:
            assert any('BUYING_POWER' in reason for reason in outcome.reasons.values())
            assert not broker.posts
            assert not any(store.holdings('paper', 'alpha').values())
        else:
            assert run(executor, identity).phase == 'COMPLETE'
            assert len(broker.posts) == 1
            assert broker.posts[0].quantity == 12
            assert store.holdings('paper', 'alpha') == {'SPY': D(12)}
            assert store.cash('paper', 'alpha') == 880
            store.close()
            store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
            executor = PortfolioExecutor(broker, store, quote_currency='USD', clock=lambda: NOW)
            assert decision(executor, composite.targets, kind='quantity_deltas') == identity
            assert run(executor, identity).phase == 'COMPLETE'
            assert len(broker.posts) == 1
            assert store.holdings('paper', 'alpha') == {'SPY': D(12)}
            assert store.cash('paper', 'alpha') == 880
        assert composite.state['checkpoint']['portfolio'] == private
    finally:
        store.close()
