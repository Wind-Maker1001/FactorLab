"""Interval economics and the existing daily export ingestion path."""
import copy
import importlib.util
import json
from pathlib import Path

import pytest

from factorlab.experiments.execution_comparison import compare_execution, daily_csv_source
from factorlab.experiments.tracker import ExperimentTracker

IDENTITY = dict(strategy_id='grid', config_hash='config-v1', package_hash='package-v1', currency='USDT')
TIMES = [f'2025-01-0{i}T00:00:00+00:00' for i in range(1, 5)]


def source(rows, window=None):
    return dict(identity=dict(IDENTITY), window=window or [TIMES[0], TIMES[3]], rows=[
        dict(start=TIMES[i], end=TIMES[i + 1], **row) for i, row in enumerate(rows)])


def evidence():
    research = source([dict(signal_return=.1, target_return=.05),
                       dict(signal_return=-.1, target_return=.02),
                       dict(signal_return=.5, target_return=.6)])
    execution = source([dict(actual_gross_return=.04, actual_net_return=.03, fees=2,
                             slippage=1, funding=-3, position_deviation=10,
                             data_latency_ms=20, execution_latency_ms=30, risk_triggers=0),
                        dict(actual_gross_return=.01, actual_net_return=.005, fees=4,
                             slippage=2, funding=1, position_deviation=20,
                             data_latency_ms=40, execution_latency_ms=50, risk_triggers=2),
                        dict(actual_net_return=9)])
    return dict(identity=IDENTITY, window=[TIMES[0], TIMES[2]], research=research, execution=execution)


def test_real_calculation_and_signs():
    report = compare_execution(**evidence())
    m = report['portfolio_metrics']
    assert m['signal_return'] == pytest.approx(-.01)
    assert m['target_return'] == pytest.approx(.071)
    assert m['actual_gross_return'] == pytest.approx(.0504)
    assert m['actual_net_return'] == pytest.approx(.03515)
    assert m['fees'] == 6
    assert m['slippage'] == 3
    assert m['funding'] == -2
    assert m['position_deviation'] == 15
    assert m['data_latency_ms'] == 30
    assert m['execution_latency_ms'] == 40
    assert m['risk_triggers'] == 2
    assert m['target_minus_signal_return'] == pytest.approx(.081)
    assert m['actual_gross_minus_target_return'] == pytest.approx(-.0206)


def test_common_window_intersection_excludes_end():
    args = evidence()
    args['window'] = [TIMES[0], TIMES[3]]
    args['execution']['window'] = [TIMES[1], TIMES[2]]
    args['execution']['rows'] = args['execution']['rows'][1:2]
    report = compare_execution(**args)
    assert report['portfolio_metrics']['signal_return'] == pytest.approx(-.1)
    assert report['portfolio_metrics']['fees'] == 4
    assert report['validation']['execution_comparison']['intervals'] == 1


@pytest.mark.parametrize('mutation', ['partial', 'gap', 'overlap', 'empty', 'timezone'])
def test_invalid_windows(mutation):
    args = evidence()
    if mutation == 'partial':
        args['window'][0] = '2025-01-01T12:00:00+00:00'
    elif mutation == 'gap':
        args['execution']['rows'].pop(0)
    elif mutation == 'overlap':
        args['execution']['rows'][1]['start'] = TIMES[0]
    elif mutation == 'empty':
        args['window'] = ['2026-01-01T00:00:00Z', '2026-01-02T00:00:00Z']
    else:
        args['window'][0] = '2025-01-01'
    with pytest.raises(ValueError):
        compare_execution(**args)


@pytest.mark.parametrize('field', ['strategy_id', 'config_hash', 'package_hash', 'currency'])
def test_identity_conflict(field):
    args = evidence()
    args['execution']['identity'][field] = 'different'
    with pytest.raises(ValueError, match='identity conflict'):
        compare_execution(**args)


def test_missing_is_not_zero():
    args = evidence()
    del args['execution']['rows'][1]['fees']
    args['execution']['rows'][0]['funding'] = None
    del args['execution']['rows'][1]['actual_gross_return']
    m = compare_execution(**args)['portfolio_metrics']
    assert m['fees'] is None
    assert m['funding'] is None
    assert m['actual_gross_return'] is None
    assert m['actual_gross_minus_target_return'] is None
    assert m['risk_triggers'] == 2


@pytest.mark.parametrize('field,value', [('fees', -1), ('slippage', -1), ('signal_return', float('nan')),
                                         ('risk_triggers', True)])
def test_bad_numeric_observations(field, value):
    args = evidence()
    group = 'research' if field == 'signal_return' else 'execution'
    args[group]['rows'][0][field] = value
    with pytest.raises(ValueError):
        compare_execution(**args)


@pytest.mark.parametrize('timestamp_position', ['start', 'end'])
def test_daily_nav_does_not_bridge_missing_intervals(tmp_path, timestamp_position):
    path = tmp_path / 'gapped.csv'
    path.write_text('date,equity,return\n' +
                    f'{TIMES[0]},100,.02\n{TIMES[2]},110,.03\n{TIMES[3]},121,.04\n',
                    encoding='utf-8')
    window = ['2024-12-31T00:00:00+00:00', '2025-01-05T00:00:00+00:00']
    options = dict(identity=IDENTITY, window=window, role='execution',
                   period_seconds=86400, initial_equity=100,
                   timestamp_position=timestamp_position)
    ledger = daily_csv_source(path, **options)
    assert ledger['rows'][1]['actual_net_return'] is None
    assert ledger['rows'][2]['actual_net_return'] == pytest.approx(.1)
    gap = ledger['rows'][1]
    interval = [gap['start'], gap['end']]
    research = dict(identity=IDENTITY, window=interval,
                    rows=[dict(start=gap['start'], end=gap['end'],
                               signal_return=.01, target_return=.01)])
    report = compare_execution(identity=IDENTITY, window=interval,
                               research=research, execution=ledger)
    assert report['portfolio_metrics']['actual_net_return'] is None
    explicit = daily_csv_source(path, return_column='return', **options)
    assert explicit['rows'][1]['actual_net_return'] == .03


def test_daily_csv_and_tracker_cli(tmp_path):
    daily = tmp_path / 'daily.csv'
    daily.write_text('date,equity,fee,slippage\n' +
                     f'{TIMES[0]},103,2,1\n{TIMES[1]},104,1,0.5\n', encoding='utf-8')
    window = TIMES[:1] + TIMES[2:3]
    ledger = daily_csv_source(daily, identity=IDENTITY, window=window, role='execution',
                              period_seconds=86400, initial_equity=100)
    args = evidence()
    args['execution'] = ledger
    report = compare_execution(**args)
    assert report['portfolio_metrics']['actual_net_return'] == pytest.approx(.04)
    assert report['portfolio_metrics']['actual_gross_return'] is None
    assert report['portfolio_metrics']['funding'] is None
    tracker = ExperimentTracker(tmp_path / 'tracker')
    tracker.create_experiment('exp', dict(model='grid', parameters={}, factors=[], dataset={}, label={},
        windows={'train': None, 'validation': None, 'test': window}, walk_forward={}, costs=None))
    payload = copy.deepcopy(args)
    payload['execution'] = dict(identity=IDENTITY, window=window,
        daily_csv=dict(path='daily.csv', role='execution', period_seconds=86400, initial_equity=100))
    input_path = tmp_path / 'input.json'
    input_path.write_text(json.dumps(payload), encoding='utf-8')
    metadata = tmp_path / 'metadata.json'
    metadata.write_text(json.dumps(dict(code={'commit': None, 'tree': None}, environment={},
                                         command=['compare_execution'], status='SUCCEEDED')), encoding='utf-8')
    script = Path(__file__).resolve().parents[2] / 'tools' / 'strategies' / 'compare_execution.py'
    spec = importlib.util.spec_from_file_location('compare_execution_cli', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.main(['--input', str(input_path), '--output', str(tmp_path / 'report.json'),
                        '--tracker', str(tracker.root), '--experiment-id', 'exp', '--run-id', 'run',
                        '--run-metadata', str(metadata)]) == 0
    run = tracker.get_run('run')['payload']['run']
    assert run['portfolio_metrics']['actual_net_return'] == pytest.approx(.04)
    assert run['validation']['execution_comparison']['identity'] == IDENTITY
    assert Path(run['artifacts']['execution_comparison']['path']).is_file()


def test_account_replay_csv_uses_explicit_end_clock_and_fee_column(tmp_path):
    path = tmp_path / 'daily.csv'
    path.write_text('timestamp,equity,fees,funding\n' + f'{TIMES[1]},101,2,-1\n', encoding='utf-8')
    result = daily_csv_source(path, identity=IDENTITY, window=[TIMES[0], TIMES[1]],
        role='execution', period_seconds=86400, initial_equity=100,
        time_column='timestamp', timestamp_position='end', fee_column='fees')
    row = result['rows'][0]
    assert row['start'] == TIMES[0]
    assert row['end'] == TIMES[1]
    assert row['fees'] == 2
    assert row['funding'] == -1
    assert row['actual_net_return'] == pytest.approx(.01)


def test_research_csv_explicit_return_column(tmp_path):
    path = tmp_path / 'daily.csv'
    path.write_text('date,return\n' + f'{TIMES[0]},0.12\n', encoding='utf-8')
    result = daily_csv_source(path, identity=IDENTITY, window=[TIMES[0], TIMES[1]],
                              role='signal', period_seconds=86400, return_column='return')
    assert result['rows'][0]['signal_return'] == .12
    with pytest.raises(ValueError, match='explicit return column'):
        daily_csv_source(path, identity=IDENTITY, window=[TIMES[0], TIMES[1]],
                         role='target', period_seconds=86400)
