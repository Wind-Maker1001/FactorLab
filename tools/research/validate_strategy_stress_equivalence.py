"""Compare historical zero-stress replays with their native account interfaces."""
import argparse
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from validate_strategy_stress import build_signal, build_grid, build_funding
from factorlab.experiments.strategy_stress import write_json
from factorlab.research.strategy_stress import Scenario


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('signal-inputs', 'grid-bars', 'funding-data', 'terminal-funding', 'frozen-targets', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    evidence = {}
    signal = build_signal(args.signal_inputs)
    from factorlab.research.external_validation.replay import FactorLabIndependentBacktester, build_signal_provider
    expected = FactorLabIndependentBacktester(**signal.execution).run(
        build_signal_provider(signal.version, signal.market, package_dir=signal.package_dir, **signal.provider_options),
        signal.market, window_name=signal.window_name, start=signal.start, end=signal.end, output_level='full')
    actual = signal.replay().native
    for field in ('daily', 'fills', 'orders', 'targets'):
        pd.testing.assert_frame_equal(getattr(actual, field), getattr(expected, field), check_exact=True)
    assert actual.summary == expected.summary
    evidence['signal'] = dict(exact_native_tables=['daily','fills','orders','targets'],
        accounting_audit=actual.accounting_audit, summary=actual.summary)

    grid = build_grid(args.grid_bars)
    from factorlab.experiments.grid_paper import run_experiment
    _, expected = run_experiment(None, bars=grid.bars, config=grid.config, rules=grid.rules,
        in_memory_store=True, return_artifacts=True, **grid.execution)
    summary, actual = grid.replay().native
    for field in ('daily', 'ledger'):
        pd.testing.assert_frame_equal(actual[field], expected[field], check_exact=True)
    assert summary == expected['result']
    evidence['grid'] = dict(exact_native_tables=['daily','ledger'], final=summary['final'],
        totals=summary['totals'], lifecycle=summary['lifecycle'])

    carry = build_funding(args.funding_data, args.terminal_funding)
    targets = carry.intent_factory(carry.bars, carry.funding, (), scenario=Scenario(), path_id=0)
    frozen = pd.read_parquet(args.frozen_targets).reindex(columns=list(carry.bars))
    pd.testing.assert_frame_equal(targets, frozen, check_exact=True)
    from factorlab.research.multi_mechanism_execution import replay
    expected = replay(carry.bars, frozen, carry.funding, carry.rules, carry.start, carry.end,
        output_level='full', **carry.execution)
    actual = carry.replay().native
    for field in ('daily', 'fills'):
        pd.testing.assert_frame_equal(actual[field], expected[field], check_exact=True)
    assert actual['orders'] == expected['orders']
    assert actual['audit'] == expected['audit']
    assert actual['summary'] == expected['summary']
    assert actual['terminal'] == expected['terminal']
    evidence['funding'] = dict(exact_native_tables=['daily','fills','orders','audit'],
        frozen_targets_exact=True, summary=actual['summary'], terminal=actual['terminal'])
    write_json(args.output, evidence)
    print(json.dumps(dict(zero_stress='EXACT_NATIVE_EQUIVALENCE', strategies=list(evidence))), flush=True)


if __name__ == '__main__':
    main()
