import json
from pathlib import Path

from factorlab.dataset.identity import file_hash
import factorlab.research.cross_sectional_economics as economics

import pandas as pd
import pytest

from factorlab.research.cross_sectional_checkpoint import load_completed
from factorlab.research.cross_sectional_data import ResearchPanel
from factorlab.research.cross_sectional_economics import run_economic_validation
from factorlab.research.cross_sectional_parallel import replay_task

from factorlab.research.cross_sectional_economics import economic_summary, replay_window


def test_resume_skips_committed_replays_and_preserves_original_journal(tmp_path, monkeypatch):
    index = pd.date_range('2024-01-01', periods=12*24, freq='h', tz='UTC')
    daily = index[index.hour == 23]
    frame = pd.DataFrame(dict(open=100., high=100., low=100., close=100., volume=10000., quote_volume=1e7), index=index)
    events = pd.DataFrame(dict(timestamp=index[::8], rate=0., mark=100.))
    rule_identity = dict(filters=[dict(filterType='MARKET_LOT_SIZE', stepSize='.01', minQty='.01'),
        dict(filterType='PRICE_FILTER', tickSize='.01'), dict(filterType='MIN_NOTIONAL', notional='1')])
    panel = ResearchPanel(dict(A=frame, B=frame), dict(A=events, B=events),
        {s: dict(contract=rule_identity) for s in ['A', 'B']}, [])
    case = dict(id='base', fee_multiplier=1, slippage_multiplier=1, capacity_multiplier=1, fill_ratio=1, delay_bars=0)
    contract = dict(historical_scope=index[0].isoformat()+'/'+(index[-1]+pd.Timedelta(hours=1)).isoformat(),
        universe=dict(min_history_hours=2, liquidity_hours=2, min_quote_volume=1,
                      completeness_fraction=1, max_assets=2),
        execution=dict(fee_rate=0, slippage_bps=0, participation=1), cost_cases=[case],
        portfolio=dict(initial_capital_usdt=10000, reserve_trigger_initial_capital_fraction=.1,
            reserve_restore_initial_capital_fraction=.2, max_validation_selected_finalists=1))
    definition = dict(contract=contract, eligible_symbols=['A', 'B'], combinations=[],
        candidates=[dict(id='one', parameters=dict(method='equal', k=1, gross=.4)),
                    dict(id='two', parameters=dict(method='notional_neutral', k=1, gross=.4))])
    factors = tmp_path/'factors'
    (factors/'scores').mkdir(parents=True)
    pd.DataFrame(dict(A=1., B=-1.), index=daily).to_parquet(factors/'scores'/'score.parquet')
    fold = dict(id='fold-01', train=[index[0].isoformat(), index[5*24].isoformat()],
                validation=[index[6*24].isoformat(), index[9*24].isoformat()],
                test=[index[9*24].isoformat(), (index[-1]+pd.Timedelta(hours=1)).isoformat()])
    (factors/'validation-locks.json').write_text(json.dumps([dict(fold=fold,
        factors=[dict(id='signal', score='score', direction=1, train_rank_ic=.1)])]))
    output = tmp_path/'output'
    run_economic_validation(panel, definition, factors, output, prepare_only=True)
    receipt_bytes = (output/'consumption.json').read_bytes()
    receipt = json.loads(receipt_bytes)
    binding_path = output/'checkpoint-input-identity.json'
    binding_bytes = binding_path.read_bytes()
    binding = json.loads(binding_bytes)
    implementation = 'cross_sectional_portfolios_frozen.py'
    expected_identity = file_hash(Path(economics.__file__).with_name(implementation))
    assert receipt['performance_source_identity'][implementation] == expected_identity
    assert binding['implementations'][implementation] == expected_identity
    for identities in (receipt['performance_source_identity'], binding['implementations']):
        assert 'cross_sectional_neutrality.py' not in identities
        assert identities['factorlab/metrics/risk.py'] == file_hash(Path(economics.__file__).parents[1]/'metrics/risk.py')
        assert identities == {name: file_hash(Path(economics.__file__).parents[1]/name.removeprefix('factorlab/'))
                              if name.startswith('factorlab/') else file_hash(Path(economics.__file__).with_name(name))
                              for name in identities}
    root = output/'fold-01'
    tasks = json.loads((root/'parallel-task-manifest.json').read_text())['tasks']
    first = tasks[0]
    outcome = replay_task(first)
    original = dict(**first['members'][0], **outcome['summary'])
    journal = root/'validation-attempts.jsonl'
    original_bytes = (json.dumps(original)+'\n').encode()
    journal.write_bytes(original_bytes)
    seen = []
    def serial_tasks(remaining, workers):
        for task in remaining:
            seen.extend(item['id'] for item in task['members'])
            yield task, replay_task(task)
    monkeypatch.setattr('factorlab.research.cross_sectional_economics.bounded_results', serial_tasks)
    run_economic_validation(panel, definition, factors, output, resume=True)
    assert original['id'] not in seen
    assert len(seen) == 1
    assert journal.read_bytes() == original_bytes
    rows, fragments = load_completed(root)
    assert len(rows) == 2 and not fragments
    run_economic_validation(panel, definition, factors, output, resume=True)
    assert len(seen) == 1
    assert (output/'consumption.json').read_bytes() == receipt_bytes
    assert binding_path.read_bytes() == binding_bytes
    real_hash = economics.file_hash
    with monkeypatch.context() as changed_source:
        changed_source.setattr(economics, 'file_hash',
            lambda path: '0' * 64 if Path(path).name == implementation else real_hash(path))
        with pytest.raises(ValueError, match='checkpoint input identity changed'):
            run_economic_validation(panel, definition, factors, output, resume=True)
    assert binding_path.read_bytes() == binding_bytes
    assert journal.read_bytes() == original_bytes
    fresh_output = tmp_path/'fresh-output'
    run_economic_validation(panel, definition, factors, fresh_output)
    assert (fresh_output/'execution-progress.json').is_file()
    assert (fresh_output/'fold-01/economic-validation-lock.json').is_file()
    seen_before_rejection = list(seen)
    pd.DataFrame(dict(A=-1., B=1.), index=daily).to_parquet(factors/'scores'/'score.parquet')
    with pytest.raises(ValueError, match='checkpoint input identity changed'):
        run_economic_validation(panel, definition, factors, output, resume=True)
    assert seen == seen_before_rejection


def test_window_starts_cash_and_does_not_consume_old_target():
    index = pd.date_range('2024-01-01', periods=12, freq='h', tz='UTC')
    bars = {'A': pd.DataFrame(dict(open=100., high=100., low=100., close=100., volume=10000.), index=index)}
    rules = {'A': dict(stepSize='.01', minQty='.01', minNotional='1', tickSize='.01')}
    definition = dict(contract=dict(execution=dict(fee_rate=0, slippage_bps=0, participation=1),
        portfolio=dict(initial_capital_usdt=10000, reserve_trigger_initial_capital_fraction=.1,
                       reserve_restore_initial_capital_fraction=.2)))
    case = dict(fee_multiplier=1, slippage_multiplier=1, capacity_multiplier=1, fill_ratio=1, delay_bars=0)
    target = pd.DataFrame(dict(A=[.8]), index=index[:1])
    result = replay_window(bars, {}, rules, target, [index[4], index[-1]], definition, case)
    summary = economic_summary(result)
    assert summary['trades'] == 0
    assert summary['net_return'] == 0
    assert summary['fully_liquidated']
    target = pd.DataFrame(dict(A=[.8]), index=index[3:4])
    result = replay_window(bars, {}, rules, target, [index[4], index[-1]], definition, case)
    assert result['fills'].timestamp.iloc[0] == index[4]
    assert economic_summary(result)['trades'] == 2
