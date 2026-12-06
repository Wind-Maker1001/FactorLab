"""Bounded adapter contract regressions for the second review."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from tests.research.test_strategy_package_replay import fixture as cash_fixture
from tests.research.test_strategy_package_funding import fixture as funding_fixture
from factorlab.research.strategy_package_replay import run_replay
from factorlab.research.strategy_package_funding import run_funding_replay
from factorlab.experiments.strategy_package_workloads import validate_inputs


def test_discovery_declares_usdm_financial_boundaries():
    from factorlab.experiments.research_discovery import capabilities, describe
    description = describe('strategy_package_replay')
    text = json.dumps(description)
    assert '"evaluation_benchmark": "cash"' in text
    assert '"historical_observations": false' in text
    assert 'historical=True' in text
    assert 'historical=True' in json.dumps(capabilities())


@pytest.mark.parametrize('market', ['us_equity', 'china_ashare'])
@pytest.mark.parametrize('mode', ['hold', 'below_lot'])
def test_cash_zero_fill(tmp_path, market, mode):
    release, definition, inputs = cash_fixture(tmp_path, market, trade_mode=mode)
    out = tmp_path / 'out'
    report = run_replay(release, definition, inputs, out)
    assert report['trades'] == 0
    assert report['final_nav'] == 1
    assert report['final_cash'] == 10000
    for metric in ('number_of_trades', 'total_transaction_cost', 'portfolio_turnover'):
        assert report['metrics'][metric] == {'value': 0.0, 'status': 'OK', 'reason': ''}
    assert (out / 'evaluation.json').is_file()
    assert (out / 'study.json').is_file()


@pytest.mark.parametrize('market', ['us_equity', 'china_ashare'])
def test_cash_historical_targets_rejected_before_publication(tmp_path, market):
    release, definition, inputs = cash_fixture(tmp_path, market, historical_targets=True)
    out = tmp_path / 'out'
    with pytest.raises(ValueError, match='historical observation cannot propose execution'):
        run_replay(release, definition, inputs, out)
    assert (out / 'decision_receipts.jsonl').read_text() == ''
    assert json.loads((out / 'checkpoint.json').read_text())['committed_count'] == 0


@pytest.mark.parametrize('days', [['16', '17', '18'], ['16', '26', '30']])
def test_usdm_daily_valuation_coverage(tmp_path, monkeypatch, days):
    from factorlab.research.strategy_package_funding import validate_records
    release, definition, inputs = funding_fixture(tmp_path)
    records = json.loads(inputs['events'].read_text())
    for record, day in zip(records, days):
        old = record['event']['event_time']
        new = old.replace('2026-11-16', '2026-11-' + day)
        def clocks(value):
            if isinstance(value, dict):
                return {k: clocks(v) for k, v in value.items()}
            if isinstance(value, list):
                return [clocks(v) for v in value]
            return new if value == old else value
        record.update(clocks(record))
    inputs['events'].write_text(json.dumps(records))
    if days == ['16', '17', '18']:
        validate_records(records)
        out = tmp_path / 'out'
        run_funding_replay(release, definition, inputs, out)
        evaluation = json.loads((out / 'evaluation.json').read_text())
        assert evaluation['context']['calendar'] == ['2026-11-16', '2026-11-17', '2026-11-18']
        assert evaluation['context']['periods_per_year'] == 365
    else:
        monkeypatch.setenv('FACTORLAB_RESEARCH_STRATEGY_ROOT', str(release.parent))
        definition_path = tmp_path / 'definition.json'
        definition_path.write_text(json.dumps(definition))
        with pytest.raises(ValueError, match='every UTC calendar day'):
            validate_inputs(dict(inputs, definition=definition_path))
        with pytest.raises(ValueError, match='every UTC calendar day'):
            run_funding_replay(release, definition, inputs, tmp_path / 'out')
        assert not (tmp_path / 'out').exists()


@pytest.mark.parametrize('rate', [float('inf'), float('-inf'), float('nan')])
def test_usdm_nonfinite_risk_free_rate_rejected(tmp_path, rate):
    from factorlab.research.strategy_package_funding import validate_definition
    _, definition, _ = funding_fixture(tmp_path)
    definition['evaluation']['risk_free_rate'] = rate
    with pytest.raises(ValueError, match='invalid risk_free_rate'):
        validate_definition(definition)


@pytest.mark.parametrize('benchmark', ['SPY', '000300.SH', 'BTCUSDT'])
def test_usdm_benchmark_rejected_at_admission_and_execution(tmp_path, benchmark, monkeypatch):
    release, definition, inputs = funding_fixture(tmp_path)
    definition['evaluation']['benchmark'] = benchmark
    definition_path = tmp_path / 'definition.json'
    definition_path.write_text(json.dumps(definition))
    monkeypatch.setenv('FACTORLAB_RESEARCH_STRATEGY_ROOT', str(release.parent))
    with pytest.raises(ValueError, match='explicit cash benchmark'):
        validate_inputs(dict(inputs, definition=definition_path))
    with pytest.raises(ValueError, match='explicit cash benchmark'):
        run_funding_replay(release, definition, inputs, tmp_path / 'out')
    assert not (tmp_path / 'out').exists()


@pytest.mark.parametrize('historical_index', [0, 1, 2])
@pytest.mark.parametrize('restoring', [False, True])
def test_usdm_warmup_rejected_before_account_or_recovery(tmp_path, monkeypatch, historical_index, restoring):
    from factorlab.research import strategy_package_funding as module
    release, definition, inputs = funding_fixture(tmp_path)
    out = tmp_path / 'out'
    if restoring:
        original = module._save
        def interrupt(path, value):
            if path.name == 'checkpoint.json' and value['committed_count'] == 1:
                raise InterruptedError('account committed')
            original(path, value)
        with monkeypatch.context() as patch:
            patch.setattr(module, '_save', interrupt)
            with pytest.raises(InterruptedError):
                run_funding_replay(release, definition, inputs, out)
    records = json.loads(inputs['events'].read_text())
    records[historical_index]['event']['historical'] = True
    inputs['events'].write_text(json.dumps(records))
    definition_path = tmp_path / 'definition.json'
    definition_path.write_text(json.dumps(definition))
    monkeypatch.setenv('FACTORLAB_RESEARCH_STRATEGY_ROOT', str(release.parent))
    monkeypatch.setattr(module, 'PaperStore', lambda *args: pytest.fail('account store accessed'))
    with pytest.raises(ValueError, match='historical=True warmup is unsupported'):
        validate_inputs(dict(inputs, definition=definition_path))
    with pytest.raises(ValueError, match='historical=True warmup is unsupported'):
        run_funding_replay(release, definition, inputs, out)
    if not restoring:
        assert not out.exists()


@pytest.mark.skipif(not os.environ.get('FACTORLAB_ROUND2_WHEEL_COMMIT'),
                    reason='requires a commit-pinned installed research wheel')
@pytest.mark.parametrize('market', ['us_equity', 'china_ashare', 'binance_usdm'])
@pytest.mark.parametrize('mode', ['hold', 'below_lot', 'normal'])
def test_installed_runner_round2(tmp_path, monkeypatch, market, mode):
    import factorlab
    from tests.research.test_strategy_package_funding import _zero_fill_fixture
    commit = os.environ['FACTORLAB_ROUND2_WHEEL_COMMIT']
    assert 'site-packages' in str(Path(factorlab.__file__))
    if market == 'binance_usdm':
        release, definition, inputs = (funding_fixture(tmp_path) if mode == 'normal' else
            _zero_fill_fixture(tmp_path, mode='hold' if mode == 'hold' else 'below_step'))
    else:
        release, definition, inputs = cash_fixture(tmp_path, market, trade_mode=mode)
    definition_path = tmp_path / 'definition.json'
    definition_path.write_text(json.dumps(definition))
    inputs = dict(inputs, definition=definition_path)
    manifest = dict(schema_version=1, commit=commit, timeout_seconds=600, budget_cu=0,
        tasks=[dict(id='replay', entry='strategy_package_replay', parameters={},
            inputs={k: str(v.relative_to(tmp_path)) for k, v in inputs.items()},
            device='cpu', memory_budget_mb=1024, gpu_memory_limit_mb=None,
            timeout_seconds=300, outputs=['definition.json', 'study.json'])])
    manifest_path = tmp_path / 'manifest.json'
    manifest_path.write_text(json.dumps(manifest))
    monkeypatch.setenv('FACTORLAB_RESEARCH_STRATEGY_ROOT', str(release.parent))
    def cli(*args, expected=0):
        result = subprocess.run([sys.executable, '-I', '-m',
            'factorlab.experiments.research_batch', *map(str, args)],
            capture_output=True, text=True)
        assert result.returncode == expected, result.stdout + result.stderr
        return json.loads(result.stdout) if result.stdout.strip() else None
    assert cli('validate', '--json', '--manifest', manifest_path)['valid']
    assert cli('plan', '--json', '--manifest', manifest_path)['runnable']
    local = tmp_path / 'local'
    assert cli('local', '--manifest', manifest_path, '--output', local)['state'] == 'SUCCEEDED'
    cli('unpack', '--source', local, '--output', tmp_path / 'unpacked')
    records = cli('results', '--tracker', local / 'tracker')['records']
    assert records
    studies = list(local.rglob('study.json'))
    assert studies
    report = json.loads(studies[0].read_text())
    assert list(local.rglob('evaluation.json'))
    trades = report.get('trades', report.get('orders'))
    if mode == 'normal':
        assert trades > 0
    else:
        assert trades == 0
        assert report['final_nav'] == 1
        for metric in ('number_of_trades', 'total_transaction_cost', 'portfolio_turnover'):
            assert report['metrics'][metric]['value'] == 0
    if market == 'binance_usdm':
        for benchmark in ('SPY', '000300.SH', 'BTCUSDT'):
            definition['evaluation']['benchmark'] = benchmark
            definition_path.write_text(json.dumps(definition))
            for action in ('validate', 'plan'):
                rejected = cli(action, '--json', '--manifest', manifest_path, expected=2)
                assert not rejected['valid']
                assert 'cash benchmark' in json.dumps(rejected)
        definition['evaluation']['benchmark'] = 'cash'
        definition_path.write_text(json.dumps(definition))
        events = json.loads(inputs['events'].read_text())
        events[0]['event']['historical'] = True
        inputs['events'].write_text(json.dumps(events))
        for action in ('validate', 'plan'):
            rejected = cli(action, '--json', '--manifest', manifest_path, expected=2)
            assert not rejected['valid']
            assert 'historical=True' in json.dumps(rejected)
    evidence = os.environ.get('FACTORLAB_ROUND2_EVIDENCE_DIR')
    if evidence:
        Path(evidence, market + '-' + mode + '.json').write_text(json.dumps(dict(
            commit=commit, installed_module=factorlab.__file__, market=market, mode=mode,
            runner='SUCCEEDED', unpack='SUCCEEDED', tracker_records=len(records),
            trades=trades, final_nav=report['final_nav'], metrics=report['metrics']), indent=2))
