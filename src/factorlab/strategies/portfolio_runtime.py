"""Checkpoint-owned composition of independent research accounts."""
from copy import deepcopy
from dataclasses import asdict
from datetime import date

from factorlab.trading.shadow_account import ShadowAccount, ShadowPolicy
from .risk_budget import BudgetState, combine_targets
from .resource_measurement import stage


class ShadowPortfolio:
    """Pure proposed transitions; the V2 receipt owns the durable commit.

    ``signal`` receives a sleeve configuration, its independent account snapshot,
    its strategy state, and the two session dates. It returns target_weights,
    state, and ordered adjusted-share orders.
    """

    def __init__(self, configuration, signal):
        self.configuration, self.signal = configuration, signal
        if configuration['variant'] not in {
                'expanded_equal', 'expanded_dynamic', 'native_pools_equal', 'native_pools_dynamic'}:
            raise ValueError('unknown portfolio variant')
        self.symbols = tuple(configuration['symbols'])
        self.sleeves = tuple(configuration['sleeves'])
        self.policy = ShadowPolicy(**configuration.get('account_policy', {}))

    def initial_state(self):
        return dict(version=1, variant=self.configuration['variant'],
                    sleeves={s: dict(account=asdict(ShadowAccount(
                        self.symbols, quantities=dict.fromkeys(self.symbols, 0.))), checkpoint={},
                                     target=dict.fromkeys(self.symbols, 0.), pending=None)
                             for s in self.sleeves},
                    budget=asdict(BudgetState(self.sleeves, self.configuration['method'])),
                    last_week=None, last_execution=None, last_signal=None,
                    latest_target=None, latest_target_signal=None, latest_target_execution=None)

    def transition(self, state, *, signal_date, execution_date, completed_sessions,
                   actual_margin_call=False):
        """Consume newly completed sessions, then propose the next-open targets.

        Each completed session supplies previous/open/close symbol panels. The
        caller supplies only observations available at the signal cutoff.
        """
        if signal_date >= execution_date:
            raise ValueError('signal must precede execution')
        with stage('portfolio_restore'):
            proposed = deepcopy(state) if state else self.initial_state()
        if proposed['version'] != 1 or proposed['variant'] != self.configuration['variant']:
            raise ValueError('incompatible portfolio checkpoint')
        if proposed['last_execution'] is not None and execution_date <= proposed['last_execution']:
            raise ValueError('portfolio execution sessions must increase')
        budget = BudgetState(**proposed['budget'])
        audit = []
        for session in completed_sessions:
            day = session['date']
            if day > signal_date:
                raise ValueError('unfinished session exceeds signal cutoff')
            daily, returns = {}, {}
            for sleeve in self.sleeves:
                child = proposed['sleeves'][sleeve]
                account = ShadowAccount(**child['account'])
                pending = child['pending']
                if pending is not None and pending['date'] < day:
                    raise ValueError('pending shadow execution session was skipped')
                ordered = pending['orders'] if pending is not None and pending['date'] == day else []
                with stage('portfolio_settle_' + sleeve):
                    daily[sleeve] = account.session(day, session['previous'], session['open'],
                                                     session['close'], ordered, self.policy)
                child['account'] = asdict(account)
                if pending is not None and pending['date'] == day:
                    child['pending'] = None
                returns[sleeve] = daily[sleeve]['net_daily']
            budget.append(day, returns)
            audit.append(dict(date=day, sleeves=daily))
        for sleeve in self.sleeves:
            child = proposed['sleeves'][sleeve]
            if child['pending'] is not None:
                raise ValueError('previous shadow order awaits completed market session')
            with stage('portfolio_signal_' + sleeve):
                result = self.signal(self.configuration['sleeves'][sleeve], child['account'],
                                     child['checkpoint'], signal_date, execution_date)
            child['checkpoint'] = result['state']
            if result['target_weights'] is not None:
                child['target'] = dict(result['target_weights'])
                child['target_signal_date'] = signal_date
                child['target_execution_date'] = execution_date
            child['pending'] = dict(date=execution_date, orders=result['orders'])
        iso = date.fromisoformat(execution_date).isocalendar()
        week = [iso.year, iso.week]
        target, diagnostics = None, {}
        if proposed['last_week'] != week or actual_margin_call:
            if actual_margin_call:
                target = dict.fromkeys(self.symbols, 0.)
            else:
                with stage('portfolio_budget'):
                    weights = budget.update(signal_date)
                with stage('portfolio_net'):
                    target, diagnostics = combine_targets(
                        {s: proposed['sleeves'][s]['target'] for s in self.sleeves}, weights,
                        list(self.symbols), **self.configuration.get('target_limits', {}))
            proposed['last_week'] = week
            proposed.update(latest_target=target, latest_target_signal=signal_date,
                            latest_target_execution=execution_date)
        proposed.update(budget=asdict(budget), last_signal=signal_date,
                        last_execution=execution_date)
        return dict(target_weights=target, state=proposed,
                    market_state=dict(diagnostics, budgets=dict(zip(self.sleeves, budget.weights)),
                                      allocation_information_date=budget.information_date),
                    shadow_sessions=audit)
