"""Event-state and shared-kernel equivalence for the fixed funding control."""
from copy import deepcopy
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from factorlab.research.alpha_discovery import signed_targets
from factorlab.strategies.funding_carry_runtime import FundingCarryStrategy


@pytest.fixture
def config():
    return json.loads((Path(__file__).parents[2] / 'configs/research/p14_04_alpha_discovery.json').read_text())


def test_frozen_spec_and_parameters(config):
    strategy = FundingCarryStrategy('paper', config)
    spec = strategy.describe()
    assert spec.decision_kind == 'target_weights'
    assert spec.data['warmup_bars'] == 1440
    assert spec.data['warmup_batch_bars'] == 24
    assert len(spec.symbols) * 2 * (spec.data['history_limit'] + 1) <= 20000
    config['portfolio']['k'] = 6
    with pytest.raises(ValueError, match='frozen'):
        FundingCarryStrategy('paper', config)


@pytest.mark.parametrize('budget', ['0', '-1', 'NaN', 'Infinity', '-Infinity'])
def test_rejects_invalid_execution_budget(config, budget):
    with pytest.raises(ValueError, match='execution budget'):
        FundingCarryStrategy('paper', config, execution_budget_usdt=budget)


@pytest.mark.parametrize('reverse_columns', [False, True])
def test_signed_targets_continuation_matches_batch(reverse_columns):
    index = pd.date_range('2025-01-01T23:00Z', periods=12, freq='D')
    scores = pd.DataFrame(np.random.default_rng(4).normal(size=(12, 20)), index=index)
    scores.columns = [f'S{i:02d}' for i in (reversed(range(20)) if reverse_columns else range(20))]
    scores.iloc[5, :8] = np.nan
    scores.iloc[8] = np.nan
    unused = scores * np.nan
    settings = dict(minimum_distinct_scores=3, method='notional_neutral', k=5, gross=.8, rebalance_days=3)
    expected = signed_targets(scores, unused, unused, settings)
    state, rows = None, []
    for i in range(len(scores)):
        result, state = signed_targets(scores.iloc[[i]], unused.iloc[[i]], unused.iloc[[i]],
                                       settings, initial_state=state, return_state=True)
        state = json.loads(json.dumps(state))
        rows.append(result)
    pd.testing.assert_frame_equal(pd.concat(rows), expected)


def test_warmup_forecast_and_replay(config):
    strategy = FundingCarryStrategy('paper', config)
    now = pd.Timestamp('2025-01-02T00:00Z')
    symbol = strategy.describe().symbols[0]
    event = dict(event_time=now, data_type='closed_bar', symbols={symbol: dict(history={
        'closed_bar': [dict(effective_at=now, observed_at=now, payload=dict(
            opened_at=now-pd.Timedelta(hours=1), close='100', quote_volume='10000000'))],
        'funding_forecast': [dict(effective_at=now, observed_at=now, payload=dict(funding_rate='999'))],
        'funding_settlement': [dict(effective_at=now, observed_at=now, payload=dict(
            event_id='settled', funding_rate='.001', mark_price='100'))]})})
    result = strategy.decide(event, {})
    assert all(value == 0 for value in result.targets.values())
    assert len(result.targets) == 30
    state = json.loads(json.dumps(result.state))
    replay = strategy.decide(event, state)
    assert replay.targets == {}
    assert replay.state == state
    assert len(state['funding'][symbol]) == 1
    assert strategy.migrate_state(deepcopy(state), '1') == state


@pytest.mark.parametrize('explicit_null', [False, True])
def test_missing_quote_volume_remains_null_and_fails_research_observation(config, explicit_null):
    from factorlab.research.cross_sectional_data import ResearchPanel, eligibility

    strategy = FundingCarryStrategy('paper', config)
    now = pd.Timestamp('2025-03-02T00:00Z')
    symbol = strategy.describe().symbols[0]
    hours = pd.date_range(now-pd.Timedelta(hours=1440), periods=1440, freq='h')
    observations = []
    for i, hour in enumerate(hours):
        payload = dict(opened_at=hour, close='100', quote_volume='10000000')
        if i >= 1432:
            if explicit_null:
                payload['quote_volume'] = None
            else:
                del payload['quote_volume']
        observations.append(dict(effective_at=hour+pd.Timedelta(hours=1), observed_at=now,
                                 payload=payload))
    event = dict(event_time=now, data_type='closed_bar', historical=True,
                 symbols={symbol: dict(history={'closed_bar': observations})})
    original = deepcopy(event)
    result = strategy.decide(event, {})
    assert not result.targets and not result.orders and not result.cancellations
    state = json.loads(json.dumps(result.state, allow_nan=False))
    assert event == original
    assert [state['bars'][symbol][hour.isoformat()][1] for hour in hours[-8:]] == [None]*8
    assert strategy.decide(event, state).state == state
    records = {pd.Timestamp(key): value[:2] for key, value in state['bars'][symbol].items()}
    actual = pd.DataFrame.from_dict(records, orient='index', columns=['close', 'quote_volume']).astype(float)
    expected = pd.DataFrame({'close': 100., 'quote_volume': 10000000.}, index=hours)
    expected.loc[hours[-8:], 'quote_volume'] = np.nan
    pd.testing.assert_frame_equal(actual, expected, check_freq=False)
    amount = actual.quote_volume
    observed = actual.close.notna() & actual.close.gt(0) & amount.gt(0)
    assert not observed.iloc[-8:].any()
    assert observed.rolling(720).mean().iloc[-1] == pytest.approx(712/720)
    assert amount.rolling(720, min_periods=713).sum().isna().iloc[-1]
    panel = ResearchPanel({symbol: actual}, {}, {}, [])
    assert not eligibility(panel, **config['universe']).iloc[-1, 0]
    live = strategy.decide(dict(event_time=now, data_type='closed_bar', symbols={}), state)
    assert live.state['signal']['eligible'][symbol] is False
    json.dumps(live.state, allow_nan=False)


def test_conflicting_null_observations_preserve_frozen_eligibility(config):
    from factorlab.research.cross_sectional_data import ResearchPanel, eligibility
    from factorlab.trading.storage import decode

    now = pd.Timestamp('2024-03-01T00:00Z')
    originals = [dict(symbol=symbol, opened_at=now-pd.Timedelta(hours=hour),
        closed_at=now-pd.Timedelta(hours=hour-1), close='101', quote_volume=None)
        for symbol in FundingCarryStrategy('paper', config).describe().symbols[:2]
        for hour in (2, 3)]
    hours = pd.date_range(now-pd.Timedelta(hours=1440), periods=1440, freq='h')
    strategy = FundingCarryStrategy('paper', config)
    state = strategy.decide(dict(event_time=now, data_type='funding_settlement', symbols={}), {}).state
    affected = sorted({bar['symbol'] for bar in originals})
    for symbol in affected:
        state['bars'][symbol] = {hour.isoformat(): [100., 10000000., now.value] for hour in hours}
    event = dict(event_time=now, data_type='closed_bar', historical=True, symbols={symbol: dict(
        history={'closed_bar': [dict(effective_at=bar['closed_at'], observed_at=bar['closed_at'],
            payload=bar) for bar in originals if bar['symbol'] == symbol]}) for symbol in affected})
    before = deepcopy(event)
    decision = strategy.decide(event, state)
    assert not decision.targets and not decision.orders and not decision.cancellations
    assert event == before
    json.dumps(decision.state, allow_nan=False)
    assert strategy.decide(event, decision.state).state == decision.state
    frames = {}
    for symbol in affected:
        frames[symbol] = pd.DataFrame.from_dict({pd.Timestamp(key): value[:2]
            for key, value in decision.state['bars'][symbol].items()}, orient='index',
            columns=['close', 'quote_volume']).astype(float).sort_index()
    for bar in originals:
        stored = decision.state['bars'][bar['symbol']][pd.Timestamp(bar['opened_at']).isoformat()]
        assert stored[0] == float(bar['close']) and stored[1] is None
    allowed = eligibility(ResearchPanel(frames, {}, {}, []), **config['universe'])
    for symbol, frame in frames.items():
        observed = frame.close.notna() & frame.close.gt(0) & frame.quote_volume.gt(0)
        settings = config['universe']
        expected = (observed.iloc[-1]
            and observed.sum() >= settings['min_history_hours'] * settings['completeness_fraction']
            and observed.iloc[-settings['liquidity_hours']:].mean() >= settings['completeness_fraction']
            and frame.quote_volume.iloc[-settings['liquidity_hours']:].sum() >= settings['min_quote_volume'])
        assert bool(allowed.iloc[-1][symbol]) == bool(expected)


@pytest.mark.parametrize('existing_portfolio', [False, True])
def test_historical_batches_only_update_observations(config, existing_portfolio):
    strategy = FundingCarryStrategy('paper', config)
    now = pd.Timestamp('2025-03-02T00:00Z')
    symbol = strategy.describe().symbols[0]
    state = strategy.decide(dict(event_time=now, data_type='funding_settlement', symbols={}), {}).state
    if existing_portfolio:
        state['portfolio'] = {'preserved': 'position'}
        state['last_decision'] = (now-pd.Timedelta(days=2)).isoformat()
        state['signal'] = {'preserved': 'signal'}
    original = deepcopy(state)
    for batch in range(2):
        hours = pd.date_range(now-pd.Timedelta(hours=48-batch*24), periods=24, freq='h')
        event = dict(event_time=now, data_type='closed_bar', historical=True, symbols={symbol: dict(history={
            'closed_bar': [dict(effective_at=hour+pd.Timedelta(hours=1), observed_at=now,
                payload=dict(opened_at=hour, close='100', quote_volume='10000000')) for hour in hours],
            'funding_settlement': [dict(effective_at=hours[0], observed_at=now, payload=dict(
                event_id=str(batch), funding_rate='.001', mark_price='100'))]})})
        result = strategy.decide(event, state)
        assert result.targets == {}
        assert result.orders == ()
        assert result.cancellations == ()
        assert result.state['portfolio'] == original['portfolio']
        assert result.state['last_decision'] == original['last_decision']
        assert result.state.get('signal') == original.get('signal')
        assert state == (original if batch == 0 else previous)
        state = json.loads(json.dumps(result.state))
        assert strategy.decide(event, state).state == state
        previous = deepcopy(state)
    assert len(state['bars'][symbol]) == 48
    assert len(state['funding'][symbol]) == 2
    if not existing_portfolio:
        live = strategy.decide(dict(event_time=now, data_type='closed_bar', symbols={}), state)
        assert len(live.targets) == len(strategy.describe().symbols)
        assert live.state['last_decision'] == (now-pd.Timedelta(hours=1)).isoformat()


@pytest.mark.parametrize('late_acquisition', [False, True])
@pytest.mark.parametrize('excluded', [(), ('ICPUSDT', 'FTMUSDT', 'EOSUSDT', 'WAVESUSDT')])
def test_same_open_settlement_is_excluded_and_state_is_bounded(config, late_acquisition, excluded):
    executable = [symbol for symbol in config['data']['symbols'] if symbol not in excluded]
    strategy = FundingCarryStrategy('paper', config, executable_symbols=executable)
    now = pd.Timestamp('2025-03-02T00:00Z')
    blank = dict(event_time=now, data_type='funding_settlement', symbols={})
    state = strategy.decide(blank, {}).state
    hours = pd.date_range(now-pd.Timedelta(hours=1441), periods=1441, freq='h')
    for i, symbol in enumerate(strategy.describe().symbols):
        state['bars'][symbol] = {time.isoformat(): [100., 10000000.,
            (time+pd.Timedelta(hours=1)).value] for time in hours}
        times = pd.date_range(now-pd.Timedelta(hours=176), now-pd.Timedelta(hours=8), freq='8h')
        state['funding'][symbol] = {str(j): dict(effective_at=time.isoformat(),
            observed_at=(now if late_acquisition else time).isoformat(), rate=(i-15)*.00001, mark=100.)
            for j, time in enumerate(times)}
    event = dict(event_time=now, data_type='closed_bar', symbols={})
    expected = strategy.decide(event, state)
    funded = FundingCarryStrategy('paper', config, executable_symbols=executable,
                                  execution_budget_usdt='1000')
    funded_decision = funded.decide(event, deepcopy(state))
    assert funded_decision == expected
    assert funded.describe().capital['requested'] == 1000
    assert funded.config == config
    timely = deepcopy(state)
    for records in timely['funding'].values():
        for record in records.values():
            record['observed_at'] = record['effective_at']
    reference = strategy.decide(event, timely)
    assert expected.targets == reference.targets
    assert expected.state['signal'] == reference.state['signal']
    injected = deepcopy(event)
    for symbol in strategy.describe().symbols:
        injected['symbols'][symbol] = dict(history={'funding_settlement': [dict(
            effective_at=now, observed_at=now, payload=dict(event_id='opening',
                funding_rate='999', mark_price='100'))]})
    actual = strategy.decide(injected, json.loads(json.dumps(state)))
    assert actual.targets == expected.targets
    assert set(actual.targets) == set(executable)
    assert set(actual.state['signal']['scores']) == set(config['data']['symbols'])
    for symbol in excluded:
        assert actual.state['signal']['eligible'][symbol] is False
        assert actual.state['signal']['scores'][symbol] is None
    assert float(sum(abs(value) for value in actual.targets.values())) == pytest.approx(.8)
    assert sum(actual.targets.values()) == 0
    assert max(map(len, actual.state['bars'].values())) == 1440
    assert max(map(len, actual.state['funding'].values())) <= 24
    from factorlab.strategies.protocol import decision_payload
    from factorlab.trading.storage import dumps
    assert len(dumps(decision_payload(actual)).encode('utf-8')) < 4 * 1024 * 1024
    replay = strategy.decide(injected, json.loads(json.dumps(actual.state)))
    assert replay.targets == {}
    assert replay.state == actual.state
