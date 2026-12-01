from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest

from factorlab.prediction.research.economics import evaluate, executable_value
from factorlab.prediction.research.episodes import Episodes
from factorlab.prediction.research.fees import FeeRule, order_fee, rule_at
from factorlab.prediction.replay.account import VirtualAccount
from factorlab.prediction.replay.engine import Decision, LegOrder, Replay

T = datetime(2026, 1, 1, tzinfo=timezone.utc)
REL = dict(status='PROVED', semantic_status='VERIFIED', history_status='VERIFIED')
MATRIX = dict(schema_version=1, legs=[dict(leg_id='yes'), dict(leg_id='no')],
              states=[dict(state_id='yes'), dict(state_id='no'), dict(state_id='cancel')],
              payoffs=[['1', '0'], ['0', '1'], ['0', '0']],
              refund_cost_fraction=[['0', '0'], ['0', '0'], ['1', '1']], complete=True)


def rule(platform='kalshi', **kwargs):
    return FeeRule(platform, T, T + timedelta(days=100), 'fixture:fee-evidence',
                   kwargs.pop('formula', 'zero'), kwargs.pop('rate', D(0)), D('.01'), **kwargs)


def book(at, *, price='.4', quantity='10', seq=1, digest=None):
    return NS(source=NS(platform='kalshi', received_at=at.isoformat(),
                        raw_sha256=digest or str(seq), endpoint='fixture:book'),
              contract_id='contract', token_id=None, currency='USD', sequence=seq,
              observation='websocket', levels=(NS(outcome='YES', token_id=None,
                  side='ask', price=D(price), quantity=D(quantity), derived=False),))


def order(quantity='10', leg_id='yes'):
    return LegOrder(leg_id, 'kalshi', 'contract', 'YES', None,
                    D(quantity), D(1), D('.9'), 'USD', D('.01'))


def runner(account, **kwargs):
    return Replay({'kalshi': account}, [rule()], latency=kwargs.pop('latency', timedelta(0)),
                  max_age=timedelta(seconds=5), max_skew=timedelta(seconds=1),
                  resolution=timedelta(milliseconds=50), **kwargs)


def test_refund_state_removes_false_guarantee_and_partial_legs_are_not_baskets():
    prices = dict(yes=D('.4'), no=D('.4'))
    fees = dict(yes=D('.01'), no=D('.01'))
    full = evaluate(MATRIX, dict(yes=D(1), no=D(1)), prices, fees,
                    evidence_level='B', relation=REL)
    assert full.minimum_payout == D('.8')
    assert full.net_edge == D('-.02')
    partial = evaluate(MATRIX, dict(yes=D(1), no=D(0)), prices, fees,
                       evidence_level='C', relation=REL)
    assert partial.minimum_payout == 0
    assert partial.net_edge == D('-.42')
    historical = evaluate({**MATRIX, 'complete': False}, dict(yes=D(1), no=D(1)),
                          prices, fees, evidence_level='A', relation=REL)
    assert historical.minimum_payout is None
    assert not executable_value(historical)


def test_cross_platform_fx_is_explicit_and_can_remove_nominal_positive_edge():
    matrix = {**MATRIX, 'legs': [dict(leg_id='yes', platform='polymarket'),
                                dict(leg_id='no', platform='kalshi')],
              'states': MATRIX['states'][:2], 'payoffs': MATRIX['payoffs'][:2],
              'refund_cost_fraction': MATRIX['refund_cost_fraction'][:2]}
    args = (matrix, dict(yes=D(1), no=D(1)), dict(yes=D('.49'), no=D('.49')),
            dict(yes=D(0), no=D(0)))
    with pytest.raises(ValueError, match='currency valuations'):
        evaluate(*args, evidence_level='B', relation=REL)
    result = evaluate(*args, evidence_level='B', relation=REL,
                      cost_fx=dict(yes=D(1), no=D(1)),
                      payout_fx=dict(yes=D('.95'), no=D(1)))
    assert result.net_edge == D('-.03')


def test_fee_round_once_and_missing_historical_rule_is_not_free():
    charged = rule(formula='quadratic', rate=D('.07'))
    assert order_fee(charged, [(D(1), D('.5')), (D(1), D('.5'))]) == D('.04')
    assert charged.charge(D(1), D('.5')) * 2 == D('.04')
    assert order_fee(charged, [(D('.1'), D('.5'))] * 2) == D('.01')
    with pytest.raises(ValueError, match='exactly one'):
        rule_at([charged], 'kalshi', T - timedelta(seconds=1))


def test_kalshi_official_fill_rounding_example_and_cash_alignment():
    from factorlab.prediction.research.fees import order_charges
    schedule = rule(formula='notional', rate=D('.06615'), rounding_scope='kalshi_accumulator')
    charges = order_charges(schedule, [(D('.1'), D('.55'))])
    assert charges == [D('.005')]
    assert D('.055') + charges[0] == D('.06')
    direct = rule(formula='notional', rate=D('.06615'), rounding_scope='kalshi_accumulator',
                  balance_quantum=D('.0001'))
    assert order_fee(direct, [(D('.1'), D('.55'))]) == D('.0037')
    fills = [(D(1), D('.014'))] * 20
    fees = order_charges(schedule, fills)
    assert all(fee >= 0 for fee in fees)
    assert all((q * p + fee) % D('.01') == 0 for (q, p), fee in zip(fills, fees))


def test_account_settlement_delayed_cash_and_platform_isolation():
    account = VirtualAccount('kalshi', 'USD', D(10))
    other = VirtualAccount('polymarket', 'USDC', D(10))
    account.buy('yes', D(10), D('.4'), D('.2'), T, event_id='fill')
    account.resolve('yes', T + timedelta(days=1), payout=D(1), event_id='settle')
    view = account.view(T + timedelta(days=2), {}, fx=D(1))
    assert view['available_cash'] == D('5.8')
    assert view['nav_usd'] == D('15.8')
    assert view['realized_pnl'] == D('5.8')
    assert view['unrealized_pnl'] == 0
    assert view['capital_dollar_days'] == D('8.4')
    assert view['cost_weighted_holding_days'] == D(2)
    account.pay('yes', T + timedelta(days=3), event_id='payment')
    assert account.cash == D('15.8')
    assert other.cash == 10
    with pytest.raises(ValueError, match='settled'):
        account.buy('yes', D(1), D('.4'), D(0), T + timedelta(days=4), event_id='late')


def test_cancel_refunds_entry_not_fee_and_zero_settlement():
    account = VirtualAccount('polymarket', 'USDC', D(10))
    account.buy('yes', D(2), D('.3'), D('.1'), T, event_id='fill')
    account.resolve('yes', T, payout=D(0), refund_fraction=D(1), event_id='cancel')
    account.pay('yes', T, event_id='payment')
    assert account.cash == D('9.9')
    assert account.realized == D('-.1')


def test_latency_uses_later_visible_book_not_decision_price():
    account = VirtualAccount('kalshi', 'USD', D(10))
    replay = runner(account, latency=timedelta(milliseconds=100), evidence_level='C')
    result = replay.run([book(T), book(T + timedelta(milliseconds=50), price='.8', seq=2)],
                        [Decision('episode', T, (order(),))])
    assert result[0]['legs'][0]['notional'] == 8
    assert account.inventory['yes'].cost_basis == 8


def test_cash_depth_and_repeated_snapshot_do_not_create_liquidity():
    account = VirtualAccount('kalshi', 'USD', D(2))
    replay = runner(account)
    result = replay.run([book(T), book(T + timedelta(seconds=1), digest='1')],
        [Decision('a', T, (order('10'),)),
         Decision('b', T + timedelta(seconds=1), (order('10', 'other'),))])
    assert result[0]['legs'][0]['filled'] == 5
    assert result[0]['complete'] is False
    assert result[1]['legs'][0]['filled'] == 0
    assert account.cash == 0


def test_stale_and_sequence_gap_and_unidentifiable_latency():
    account = VirtualAccount('kalshi', 'USD', D(10))
    replay = runner(account)
    result = replay.run([book(T)], [Decision('a', T + timedelta(seconds=6), (order(),))])
    assert result[0]['legs'][0]['filled'] == 0
    with pytest.raises(ValueError, match='sequence gap'):
        runner(account, evidence_level='C').run([book(T), book(T + timedelta(seconds=1), seq=3)], [])
    with pytest.raises(ValueError, match='unidentifiable'):
        runner(account, latency=timedelta(milliseconds=1))


def test_unknown_exception_payout_is_not_zero():
    matrix = {**MATRIX, 'complete': False,
              'payoffs': [*MATRIX['payoffs'], [None, None]],
              'refund_cost_fraction': [*MATRIX['refund_cost_fraction'], [None, None]],
              'states': [*MATRIX['states'], dict(state_id='unknown')]}
    result = evaluate(matrix, dict(yes=D(1), no=D(1)), dict(yes=D('.4'), no=D('.4')),
                      dict(yes=D(0), no=D(0)), evidence_level='A', relation=REL)
    assert result.minimum_payout is None
    assert result.state_payouts[-1] is None


def test_conversion_delays_cash_and_counts_fx_and_rounding_friction():
    from factorlab.prediction.replay.transfers import ConversionLedger
    accounts = {'kalshi': VirtualAccount('kalshi', 'USD', D(100)),
                'polymarket': VirtualAccount('polymarket', 'USDC', D(1))}
    ledger = ConversionLedger(accounts)
    ledger.dispatch('conversion', 'kalshi', 'polymarket', D(50), at=T,
                    arrives_at=T + timedelta(days=1), source_fx=D(1),
                    destination_fx=D('.99'), fee_fraction=D('.01'), fixed_fee=D('.1'),
                    destination_step=D('.01'))
    assert accounts['kalshi'].cash == 50
    assert accounts['polymarket'].cash == 1
    assert ledger.value({'polymarket': D('.99')}) == D('49.3911')
    assert ledger.fees_usd == D('.6089')
    with pytest.raises(ValueError, match='not arrived'):
        ledger.receive('conversion', T)
    ledger.receive('conversion', T + timedelta(days=1))
    assert accounts['polymarket'].cash == D('50.89')


def test_settlement_events_release_cash_only_at_payment_and_close_market():
    from factorlab.prediction.replay.engine import SettlementEvent
    account = VirtualAccount('kalshi', 'USD', D(10))
    events = [SettlementEvent('kalshi', 'yes', T + timedelta(days=1), 's', 'resolution', D(1)),
              SettlementEvent('kalshi', 'yes', T + timedelta(days=2), 'p', 'payment')]
    replay = runner(account)
    replay.run([book(T)], [Decision('a', T, (order(),))], events)
    assert account.cash == 16
    assert account.realized == 6
    assert not account.inventory
    assert account.capital_seconds / D(86400) == 8


def test_capacity_does_not_extrapolate_depth_or_silently_ignore_refunds():
    from factorlab.prediction.research.capacity import capacity
    matrix = {**MATRIX, 'legs': [dict(leg_id='yes', platform='kalshi'),
                                dict(leg_id='no', platform='kalshi')]}
    result = capacity(matrix, REL, {'yes': [(D('.4'), D(3))], 'no': [(D('.4'), D(2))]},
                      [rule()], at=T, budgets={'kalshi': D(100)},
                      steps={'yes': D(1), 'no': D(1)})
    assert result['displayed_basket_depth'] == 2
    assert all(row['quantity'] <= 2 for row in result['evaluated_breakpoints'])
    assert result['maximum_sampled_profitable_quantity'] == 0
    assert result['extrapolated'] is False


def test_history_join_does_not_look_ahead_and_does_not_claim_execution():
    from factorlab.prediction.research.study import explore
    matrix = {**MATRIX, 'legs': [dict(leg_id='yes', market_id='a', platform='kalshi', outcome='YES'),
                                dict(leg_id='no', market_id='b', platform='kalshi', outcome='YES')],
              'complete': False}
    config = dict(start=T.isoformat(), end=(T + timedelta(days=1)).isoformat(),
                  max_age_seconds=10, max_skew_seconds=10, episode_max_gap_seconds=10,
                  relations=[dict(relation_id='r', category='fixture', matrix=matrix, verification=REL)])
    def observation(contract, at):
        return dict(kind='Trade', source=dict(platform='kalshi', event_at=at.isoformat(),
                    received_at=(T + timedelta(days=100)).isoformat(), raw_sha256='fixture', endpoint='fixture'),
                    contract_id=contract, token_id=None, outcome='YES', price='.4')
    result = explore([observation('a', T), observation('b', T + timedelta(seconds=20))], config)
    assert result['candidate_observations'] == 0
    assert result['economically_verified_episodes'] is None
    result = explore([observation('a', T), observation('b', T + timedelta(seconds=5))], config)
    assert result['candidate_observations'] == 1
    assert result['rows'][0]['minimum_payout'] is None
    assert not result['rows'][0]['executable']
    config['relations'][0]['matrix'] = {**matrix, 'states': MATRIX['states'][:2],
                                       'payoffs': MATRIX['payoffs'][:2],
                                       'refund_cost_fraction': MATRIX['refund_cost_fraction'][:2]}
    rows = [observation('a', T), observation('b', T),
            observation('unrelated', T + timedelta(seconds=1)),
            observation('a', T + timedelta(seconds=2)), observation('b', T + timedelta(seconds=2))]
    assert explore(rows, config)['independent_episodes'] == 1


def test_replay_json_boundary_runs_cash_settlement_end_to_end():
    from factorlab.prediction.replay.cli import run
    config = dict(accounts={'kalshi': dict(currency='USD', initial_cash='10')},
                  fee_rules=[dict(platform='kalshi', effective_from=T.isoformat(),
                                  effective_to=(T + timedelta(days=10)).isoformat(),
                                  source='fixture', formula='zero', rate='0', quantum='.01', rounding_scope='order')],
                  decisions=[dict(episode_id='a', observed_at=T.isoformat(), legs=[dict(
                      leg_id='yes', platform='kalshi', contract_id='contract', outcome='YES', token_id=None,
                      quantity='10', step='1', limit_price='.4', currency='USD', price_tick='.01')])],
                  settlements=[dict(platform='kalshi', leg_id='yes', observed_at=(T + timedelta(days=i)).isoformat(),
                                    event_id=kind, kind=kind, payout='1')
                               for i, kind in [(1, 'resolution'), (2, 'payment')]],
                  valuation=dict(at=(T + timedelta(days=3)).isoformat(), marks={'kalshi': {}}, fx={'kalshi': '1'}),
                  latency_ms=0, max_age_ms=5000, max_skew_ms=1000, resolution_ms=50,
                  evidence_level='B', assumptions=['synthetic local fixture'])
    record = dict(kind='OrderBookSnapshot', source=dict(platform='kalshi', received_at=T.isoformat(),
                    raw_sha256='fixture', endpoint='fixture'), contract_id='contract', token_id=None,
                  currency='USD', native_price_unit='dollars', sequence=1, observation='rest',
                  levels=[dict(outcome='Yes', token_id=None, side='ask', price='.4', quantity='10', derived=False)])
    result = run(config, [record])
    assert result['portfolio']['nav_usd'] == 16
    assert result['portfolio']['available_usd'] == 16
    assert result['completion_rate'] == 1
    assert result['platforms'][0]['cost_weighted_holding_days'] == 2


def test_episodes_merge_positive_samples_and_report_interval_censoring():
    episodes = Episodes(timedelta(seconds=2))
    for i, edge in enumerate([D(-1), D(1), D(2), D(-1), D(3), None, D(1)]):
        episodes.observe('relation', T + timedelta(seconds=i), edge)
    rows = episodes.results()
    assert len(rows) == 3
    assert rows[0]['observations'] == 2
    assert rows[0]['observed_positive_span_seconds'] == 1
    assert rows[0]['bracketing_window_seconds'] == 3
    assert rows[1]['right_censored']
    assert rows[2]['left_censored']
    assert rows[1]['group_id'] == rows[2]['group_id']
    assert len({row['group_id'] for row in rows}) == 2
