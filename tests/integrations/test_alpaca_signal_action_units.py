from datetime import datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from factorlab.integrations.alpaca.corporate_actions import (
    PreparationIncomplete, execution_quantity_ratios,
)


class Announcements:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def request(self, method, path, *, params):
        self.calls.append((method, path, params))
        return self.rows


def split(identity='avgo-2024-07-15', symbol='AVGO', day='2024-07-15', old='1', new='10'):
    return dict(id=identity, ca_type='split', initiating_symbol=symbol,
                ex_date=day, old_rate=old, new_rate=new)


def ratios(rows, symbols=('AVGO',), execution=None, recorded=()):
    return execution_quantity_ratios(Announcements(rows),
        SimpleNamespace(timezone='America/New_York'), symbols,
        signal_cutoff=datetime(2024, 7, 12, 20, tzinfo=timezone.utc),
        execution_at=execution or datetime(2024, 7, 15, 13, 30, tzinfo=timezone.utc),
        recorded_actions=recorded)


def test_avgo_real_ten_for_one_terms_apply_without_existing_position():
    assert ratios([split()]) == {'AVGO': D(10)}


def test_missing_or_conflicting_announcement_cannot_hide_posted_split():
    action = dict(symbol='AVGO', quantity_ratio=D(10),
                  effective_at=datetime(2024, 7, 15, 4, tzinfo=timezone.utc))
    for announcements in ([], [split(new='5')]):
        with pytest.raises(PreparationIncomplete, match='MISSING_OFFICIAL_SPLIT_TERMS'):
            ratios(announcements, recorded=[action])
    assert ratios([split()], recorded=[action]) == {'AVGO': D(10)}
    with pytest.raises(PreparationIncomplete, match='SPLIT_EFFECTIVE_DATE_REQUIRED'):
        ratios([split()], recorded=[dict(symbol='AVGO', quantity_ratio=D(10))])


def test_dividends_do_not_change_share_units():
    dividend = dict(id='dividend', ca_type='dividend', initiating_symbol='AVGO',
                    ex_date='2024-07-15', cash='0.53')
    assert ratios([dividend]) == {}
    assert ratios([dividend, split()]) == {'AVGO': D(10)}


def test_reverse_and_multiple_splits_compound_once_per_official_identity():
    assert ratios([split(), split('reverse', day='2024-07-14', old='4', new='1')]) == {
        'AVGO': D('2.5')}
    assert ratios([split(), split()]) == {'AVGO': D(10)}


def test_only_intervening_actions_for_requested_symbols():
    assert ratios([split(day='2024-07-12'), split('other', symbol='OTHER'),
                   split('future', day='2024-07-16')]) == {}
    assert ratios([split()], execution=datetime(2024, 7, 15, 4, tzinfo=timezone.utc)) == {
        'AVGO': D(10)}


@pytest.mark.parametrize('old,new', [('0', '10'), ('1', '-1'), ('NaN', '1')])
def test_invalid_official_terms_block(old, new):
    with pytest.raises(PreparationIncomplete, match='INVALID_OFFICIAL_SPLIT_TERMS'):
        ratios([split(old=old, new=new)])


@pytest.mark.parametrize('with_split', [False, True])
@pytest.mark.parametrize('position,amount,direction,expected', [
    ('2', 1, 'SELL', '-10'), ('-2', 1, 'BUY', '10'),
    ('0', 1, 'BUY', '10'), ('0', 1, 'SELL', '-10'),
    ('2', 2, 'SELL', '-20'), ('-2', 2, 'BUY', '20'),
])
def test_avgo_event_wiring_reaches_signal_orders_and_persisted_replay(
        tmp_path, monkeypatch, position, amount, direction, expected, with_split):
    from factorlab.integrations.alpaca.strategy_runtime import AlpacaInstance
    from factorlab.integrations.alpaca.financing import FinancingLifecycle
    from factorlab.trading.portfolio_execution import PortfolioStore
    from factorlab.trading.storage import dumps
    from test_signal_runtime import fixture

    runtime, event = fixture()
    runtime.configuration['symbol_mapping']['OLD'] = 'AVGO'
    event['symbols']['AVGO'] = event['symbols'].pop('NEW')
    event['context']['factors'] = {'AVGO': '1'}
    event['context'].update(execution_session='2024-07-15',
        coverage_start='2024-07-11', coverage_end='2024-07-15',
        calendar=[dict(date=day, open='09:30', close='16:00')
                  for day in ('2024-07-11', '2024-07-12', '2024-07-15')])
    event['event_time'] = datetime(2024, 7, 15, 13, 30, tzinfo=timezone.utc)
    for envelope in (event['symbols']['AVGO'], event['references']['REF']):
        for row, day in zip(envelope['history']['closed_bar'], ('2024-07-11', '2024-07-12')):
            row.update(observed_at=day + 'T20:00:00Z', effective_at=day + 'T20:00:00Z')
            row['payload']['session'] = day
    for row, day in zip(event['context']['benchmark']['SYNTHETIC_TOTAL_RETURN']['history'],
                        ('2024-07-11', '2024-07-12')):
        row.update(observed_at=day + 'T20:00:00Z', effective_at=day + 'T20:00:00Z')
        row['payload']['session'] = day
    ratio = D(10) if with_split else D(1)
    expected = D(expected) * ratio / 10
    event['allocation'].update(positions={'AVGO': D(position) * ratio}, cash=D(20))
    http = Announcements([split()] if with_split else [])
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    store.db.execute('INSERT INTO portfolio_allocations VALUES (?,?,?,?,?)',
                     ('test', 'instance', 'allocation', '100', '20'))
    if D(position):
        store.db.execute('INSERT INTO portfolio_claims VALUES (?,?,?,?,?,?)',
                         ('test', 'AVGO', 'instance', position, position, '100'))
    lifecycle = FinancingLifecycle(store, SimpleNamespace(), 'test',
        dict(activity_start='2024-07-11T00:00:00Z', lookback_days=7))
    historical_account = SimpleNamespace(positions=(), official_equity=D(100), maintenance_margin=D(90))
    lifecycle._record_snapshot(lifecycle._capture(historical_account,
        datetime(2024, 7, 12, 19, 59, tzinfo=timezone.utc)))
    if with_split and D(position):
        action = dict(id='avgo-split', symbol='AVGO', quantity_ratio=ratio, basis_ratio=D(1),
            cash_flow=D(0), effective_at=datetime(2024, 7, 15, 4, tzinfo=timezone.utc))
        store.db.execute('INSERT INTO portfolio_corporate_actions VALUES (?,?,?,?)',
                         ('test', 'instance', 'avgo-split', dumps(action)))
        store.db.execute('UPDATE portfolio_claims SET quantity=?', (str(D(position) * ratio),))
    lifecycle._record_snapshot(lifecycle._capture(historical_account, event['event_time']))
    runner = SimpleNamespace(store=store, adapter=SimpleNamespace(http=http),
                             executor=SimpleNamespace(adapter=SimpleNamespace()))
    data = SimpleNamespace(event=lambda *args, **kwargs: event)
    instance = AlpacaInstance(tmp_path, dict(account_id='test', instance_id='instance'),
        'package', runtime.describe(), SimpleNamespace(strategy=SimpleNamespace(binding={})),
        runner, data, clock=lambda: event['event_time'])
    monkeypatch.setattr(instance, 'allocation', lambda account: event['allocation'])
    monkeypatch.setattr('factorlab.integrations.alpaca.strategy_runtime.validate_event', lambda *args: None)
    window = SimpleNamespace(event_id='open:2024-07-15',
        signal_cutoff=datetime(2024, 7, 12, 20, tzinfo=timezone.utc))
    service = SimpleNamespace(calendar=SimpleNamespace(timezone='America/New_York'))
    account = SimpleNamespace(observed_at=event['event_time'])
    wired = instance.event(service, window, account)

    def signal(*args):
        assert args[6]['OLD'] == float(position)
        return dict(target_weights={'OLD': 0},
            orders=[dict(ticker='OLD', amount=amount, direction=direction)],
            state=args[8], market_state={}, signal_time=args[9], execution_time=args[10])

    monkeypatch.setattr(runtime, '_signal', lambda: signal)
    assert runtime.decide(wired, {}).targets == {'AVGO': D(expected)}
    http.request = lambda *args, **kwargs: pytest.fail('persisted event reacquired announcements')
    replay = instance.event(service, window, account)
    assert runtime.decide(replay, {}).targets == {'AVGO': D(expected)}
    del replay['context']['signal_allocation']
    next((tmp_path / 'events').iterdir()).write_text(dumps(replay), encoding='utf-8')
    from factorlab.strategies.events import StrategyInputUnavailable
    with pytest.raises(StrategyInputUnavailable, match='persisted event lacks historical'):
        instance.event(service, window, account)
    store.close()


@pytest.mark.parametrize('missing', ['history', 'split_terms'])
def test_unavailable_signal_basis_stops_before_decision(tmp_path, monkeypatch, missing):
    from factorlab.integrations.alpaca.strategy_runtime import AlpacaInstance
    from factorlab.trading.portfolio_execution import PortfolioStore
    from test_signal_runtime import fixture

    runtime, event = fixture()
    row = split(symbol='NEW')
    row.pop('old_rate')
    http = Announcements([row] if missing == 'split_terms' else [])
    store = PortfolioStore(tmp_path / 'missing.sqlite3')
    runner = SimpleNamespace(store=store, adapter=SimpleNamespace(http=http),
                             executor=SimpleNamespace(adapter=SimpleNamespace()))
    decision_runtime = SimpleNamespace(decide=lambda *args: pytest.fail('unqualified decision'))
    instance = AlpacaInstance(tmp_path, dict(account_id='test', instance_id='instance'),
        'package', runtime.describe(), decision_runtime, runner,
        SimpleNamespace(event=lambda *args, **kwargs: event), clock=lambda: event['event_time'])
    monkeypatch.setattr(instance, 'allocation', lambda account: event['allocation'])
    monkeypatch.setattr(instance, 'recover', lambda *args: True)
    window = SimpleNamespace(event_id='open:2024-07-15',
        signal_cutoff=datetime(2024, 7, 12, 20, tzinfo=timezone.utc))
    monkeypatch.setattr('factorlab.integrations.alpaca.strategy_runtime.schedule_window', lambda *args: window)
    service = SimpleNamespace(calendar=SimpleNamespace(
        timezone='America/New_York', regular_session=lambda at: at))
    at = datetime(2024, 7, 15, 13, 30, tzinfo=timezone.utc)
    instance.tick(service, at, SimpleNamespace(observed_at=at))
    assert instance.state['state'] == 'PREPARATION_INCOMPLETE'
    reason = ('INVALID_OFFICIAL_SPLIT_TERMS' if missing == 'split_terms'
              else 'historical account observation required')
    assert reason in instance.state['reason']
    assert not list((tmp_path / 'events').iterdir())
    assert store.db.execute('SELECT count(*) FROM portfolio_plans').fetchone()[0] == 0
    store.close()


def test_missing_split_effective_date_blocks():
    row = split()
    row['ex_date'] = None
    with pytest.raises(PreparationIncomplete, match='SPLIT_EFFECTIVE_DATE_REQUIRED'):
        ratios([row])
