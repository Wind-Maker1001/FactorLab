"""One original frozen budget-activation event for bounded coexistence measurement."""
from contextlib import closing
import json
import os
from pathlib import Path
import time


def test_frozen_budget_activation(tmp_path):
    from factorlab.strategies.loader import LoadedStrategy
    from factorlab.strategies.package import install_package
    from factorlab.trading.storage import decode, dumps
    output = Path(os.environ['P17_COEXIST_OUTPUT'])
    scenario = json.loads(Path(os.environ['P17_COEXIST_SCENARIO']).read_text())
    installed, manifest = install_package(Path(scenario['package']), tmp_path / 'installed')
    state = decode(json.loads(Path(scenario['initial_state']).read_text()))
    event = decode(json.loads(Path(scenario['events'][0]).read_text()))
    started = time.monotonic_ns()
    with closing(LoadedStrategy.from_strategy_package(installed, trusted=True, timeout=60)) as loaded:
        decision = loaded.decide(event, state)
        receipt = loaded.last_worker_receipt
    ended = time.monotonic_ns()
    portfolio = decision.state['checkpoint']['portfolio']
    report = dict(event_id=event['event_id'], package_id=manifest['package_id'],
                  started_monotonic_ns=started, ended_monotonic_ns=ended,
                  wall_seconds=(ended - started) / 1e9, worker_receipt=receipt,
                  completed_returns=len(portfolio['budget']['history']),
                  budget_information_date=portfolio['budget']['information_date'],
                  targets=dict(decision.targets), order_sequence=list(decision.order_sequence))
    (output / 'frozen-replay.json').write_text(dumps(report))
    (output / 'frozen-state.json').write_text(dumps(decision.state))
