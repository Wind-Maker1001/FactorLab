"""Composite state and real receipt recovery share the existing SQLite commit."""
from contextlib import closing
from copy import deepcopy
from decimal import Decimal

import pytest

from factorlab.strategies.decision_runtime import InstanceDecisionRuntime
from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.protocol import DecisionV2
from factorlab.strategies.portfolio_runtime import ShadowPortfolio
from test_strategy_management_v2 import package, activate, event, Execution
from test_shadow_portfolio_state import configuration, signal, session


class Composite:
    def __init__(self, loaded):
        self.__dict__.update(loaded.__dict__)
        self.loaded = loaded
        self.calls = 0

    def __getattr__(self, name):
        return getattr(self.loaded, name)

    def decide(self, incoming, state):
        self.calls += 1
        step = incoming['account']['step']
        dates = [('2020-01-02', '2020-01-03'), ('2020-01-03', '2020-01-06'),
                 ('2020-01-06', '2020-01-07')]
        cutoff, execution = dates[step]
        result = ShadowPortfolio(configuration(), signal).transition(
            state, signal_date=cutoff, execution_date=execution,
            completed_sessions=[] if step == 0 else [session(cutoff)])
        return DecisionV2('quantity_deltas', targets={'AAPL': Decimal(1)}, state=result['state'])


@pytest.mark.parametrize('crash_step', [0, 1])
def test_restart_reuses_committed_shadow_state_and_outstanding_receipt(tmp_path, crash_step):
    manifest, release = package(tmp_path)
    with closing(DeploymentStore(tmp_path / 'deployment.sqlite')) as store:
        view, loaded, _, _ = activate(store, manifest, release, 'composite')
        strategy, execution = Composite(loaded), Execution()
        runtime = InstanceDecisionRuntime(strategy, view, execution, allocation={'currency': 'USD'})
        for step in range(crash_step):
            runtime.decide(event('composite', f'event:{step}', step=step))
        incoming = event('composite', f'event:{crash_step}', step=crash_step)
        execution.fail_after_first = True
        with pytest.raises(OSError):
            runtime.decide(incoming)
        committed = deepcopy(view.checkpoint())
        assert len(view.outstanding(manifest['package_id'])) == 1
        view.close()
        with closing(store.for_instance('composite')) as restored:
            replacement = Composite(loaded)
            recovered = InstanceDecisionRuntime(replacement, restored, execution, allocation={'currency': 'USD'})
            recovered.recover()
            assert restored.outstanding(manifest['package_id']) == []
            calls = execution.calls
            recovered.decide(incoming)
            assert replacement.calls == 0
            assert execution.calls == calls
            assert restored.checkpoint() == committed
            recovered.decide(event('composite', f'event:{crash_step + 1}', step=crash_step + 1))
            checkpoint = restored.checkpoint()
            assert len(checkpoint['budget']['history']) == crash_step + 1
            assert checkpoint['sleeves']['long']['account']['quantities']['A'] == 300
            assert checkpoint['sleeves']['short']['account']['quantities']['A'] == -300
            assert checkpoint['sleeves']['long']['checkpoint']['calls'] == crash_step + 2
            assert len(execution.intents) == crash_step + 2
