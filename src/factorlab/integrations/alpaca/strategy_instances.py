"""Shared-package multi-instance host; one existing Alpaca execution journal."""
from decimal import Decimal as D
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from factorlab.strategies.decision_runtime import InstanceDecisionRuntime
from factorlab.strategies.deployment import DeploymentController, DeploymentStore
from factorlab.strategies.loader import LoadedStrategy, StrategyPackageError
from factorlab.strategies.package import load_package_sources, manifest_spec
from factorlab.trading.portfolio_execution import PortfolioStore
from .http import AlpacaError
from .adapter import OrderNotFound
from .portfolio import AlpacaPortfolioRunner
from .strategy_assets import StrategyAssetIneligible, StrategyAssets
from .strategy_data import StrategyData
from .strategy_deployment import AlpacaDeployment
from .strategy_execution import AlpacaDecisionExecution
from .strategy_runtime import AlpacaInstance
from .corporate_actions import CorporateReceiptJournal, read_announcements
from .corporate_actions import PreparationIncomplete
from .market_data.cache import MarketCache


class StrategyInstances:
    def __init__(self, root, adapter, configuration, *, clock, revision='unknown',
                 reference_provider=None, benchmark_provider=None):
        self.root, self.adapter, self.clock = Path(root), adapter, clock
        self._feed_conflicts = set()
        self._retired = set()
        self.reference_provider = reference_provider
        self.benchmark_provider = benchmark_provider
        if self.benchmark_provider is None and configuration.get('benchmark_source'):
            from .benchmark_data import LocalBenchmarkProvider, YahooSP500TRProvider, validate_benchmark_series_id
            src = configuration['benchmark_source']
            if isinstance(src, (str, Path)):
                self.benchmark_provider = LocalBenchmarkProvider(src, clock=clock)
            elif isinstance(src, dict) and src.get('provider') == 'yahoo':
                validate_benchmark_series_id(src['series_id'])
                self.benchmark_provider = YahooSP500TRProvider(clock=clock)
            elif isinstance(src, dict):
                self.benchmark_provider = LocalBenchmarkProvider(
                    src['path'],
                    series_id=src.get('series_id', '^SP500TR'),
                    source=src.get('source', 'LOCAL_SNAPSHOT:^SP500TR'),
                    clock=clock,
                    expected_sha256=src.get('sha256'),
                )
        self.store = PortfolioStore(self.root / 'portfolio.sqlite3')
        self.runner = AlpacaPortfolioRunner(adapter, self.store, order_not_found=OrderNotFound,
                                           rejection_error=AlpacaError, clock=clock)
        self.deployments = DeploymentStore(self.root / 'deployments.sqlite3')
        self.cache = MarketCache(self.root / 'history')
        self.releases = Path(configuration['releases'])
        if configuration['trusted_python'] is not True:
            raise ValueError('explicit trusted_python approval required for strategy packages')
        self.boot_id = uuid4().hex
        self.instances, self.views, self.controllers = {}, {}, {}
        self.native = {}
        self.capital.pending_commitments = self.pending_commitments
        self.store.portfolio_risk.pending_commitments = lambda account_id: self.pending_commitments(
            account_id, include_blocked_reductions=False)
        self.loaded = {}
        self.identity = None
        self.state = {'state': 'RECOVERING', 'instances': {}}
        self.execution = {'enabled': True, 'state': 'RECOVERING'}
        account = adapter.recover()
        facts = adapter.read_account_details()
        policy = configuration.get('capital_policy')
        if policy is not None:
            self.store.capital_policy.configure(account_id=facts.account_id,
                currency=policy['currency'], budget=D(policy['budget']), fee_rate=D(policy['fee_rate']),
                mode=policy.get('mode'),
                symbol_limits={symbol: D(limit) for symbol, limit in policy.get('symbol_limits', {}).items()})
        if configuration.get('portfolio_risk') is not None:
            from factorlab.trading.portfolio_risk import PortfolioRiskLimits
            if policy is None:
                raise ValueError('portfolio risk requires the shared capital policy')
            self.runner.executor.configure_portfolio_risk(facts.account_id,
                PortfolioRiskLimits.from_config(configuration['portfolio_risk']))
        for registration in configuration['instances']:
            binding = registration['binding']
            if binding['account_id'] != facts.account_id:
                raise ValueError('configured instance belongs to another Alpaca account')
            owner = binding['instance_id']
            if owner in self.views:
                raise ValueError('duplicate instance registration')
            self.deployments.register_instance(binding)
            view = self.deployments.for_instance(owner)
            self.views[owner] = view
            funding = registration['funding']
            if 'adoption_receipt_id' in funding:
                self.runner.executor.adopt_allocation(account_id=facts.account_id, strategy_id=owner,
                    allocation_id=binding['allocation_id'], capital=D(funding['capital']),
                    current_cash=D(funding['current_cash']), official_equity=facts.equity,
                    receipt_id=funding['adoption_receipt_id'])
            else:
                self.runner.executor.allocate(account_id=facts.account_id, strategy_id=owner,
                    allocation_id=binding['allocation_id'], capital=D(funding['capital']),
                    initial_cash=D(funding['initial_cash']), official_equity=facts.equity)
            if policy is not None:
                self.store.capital_policy.bind(account_id=facts.account_id, strategy_id=owner,
                    instance_id=owner, allocation_id=binding['allocation_id'],
                    logical_strategy=binding['strategy_id'])
            if self.store.capital_balance(facts.account_id, owner)[3]:
                self._retired.add(owner)
                self.state['instances'][owner] = {'state': 'RETIRED'}
                continue
            active = view.snapshot()['active']
            if (registration.get('native_v69', False)
                    and (active is None or view.manifest(active)['files'] == {
                        'strategy.py': sha256(b'from factorlab.strategies.v69_runtime import V69AlpacaStrategy as Strategy\n').hexdigest()})):
                from .native_v69 import NativeWeeklyExecution
                native = NativeWeeklyExecution(self.root, adapter, clock=clock, revision=revision,
                    runner=self.runner, deployments=self.deployments)
                if binding != native.view.binding():
                    raise ValueError('native V69 registration must preserve its original binding')
                if policy is not None:
                    self.store.capital_policy.qualify(native.strategy.spec, binding)
                native.load_package = self.load
                native.prepare_package = lambda version, owner=owner: self._prepare_native_handoff(owner, version)
                native.activate_package = lambda version, owner=owner: self._activate_native_handoff(owner, version)
                self.native[owner] = native
                continue
            snapshot = view.snapshot()
            pending = view.pending()
            package = snapshot['active'] or (pending['new'] if pending else None)
            if package is None:
                self.state['instances'][owner] = {'state': 'WAITING_PACKAGE_ACTIVATION'}
                continue
            self.attach(owner, package, account)
        self.financing = None
        if configuration.get('financing') is not None:
            from .financing import FinancingLifecycle
            self.financing = FinancingLifecycle(self.store, adapter, facts.account_id,
                                                configuration['financing'])

    def _prepare_native_handoff(self, owner, package):
        instance = self._construct_instance(owner, package, self.adapter.recover())
        if instance.runtime is None:
            raise StrategyPackageError(instance.state['reason'])
        deployment = AlpacaDeployment(instance, self.views[owner], boot_id=self.boot_id)
        service = self.native[owner].controller.adapter.market_service
        deployment.market_service = service
        if service is not None:
            deployment.market_service_for_spec = lambda spec: self._instance_service(
                instance, service, self.clock(), spec=spec)
        deployment.prepare(package)

    def _activate_native_handoff(self, owner, package):
        self.attach(owner, package, self.adapter.recover())

    def attach(self, owner, package, account):
        self._bind(owner, package, account)
        deployment = AlpacaDeployment(self.instances[owner], self.views[owner], boot_id=self.boot_id)
        self.controllers[owner] = DeploymentController(
            self.views[owner],
            deployment,
            load_strategy=self.load,
            load_sources=self.load_sources,
        )

    def load_sources(self, package_id):
        return load_package_sources(self.releases / package_id)[1]

    def load(self, package_id):
        if package_id not in self.loaded:
            manifest, _ = load_package_sources(self.releases / package_id)
            if manifest['files'] == {
                    'strategy.py': sha256(b'from factorlab.strategies.v69_runtime import V69AlpacaStrategy as Strategy\n').hexdigest()}:
                raise StrategyPackageError('native wrapper requires its original native runtime; restore the exact previous runtime')
            self.loaded[package_id] = LoadedStrategy.from_strategy_package(
                self.releases / package_id, trusted=True)
        return self.loaded[package_id]

    def _bind(self, owner, package_id, account):
        instance = self._construct_instance(owner, package_id, account)
        self.instances[owner] = instance
        self.state['instances'][owner] = dict(instance.state)
        return instance

    def _construct_instance(self, owner, package_id, account):
        view = self.views[owner]
        spec = manifest_spec(view.manifest(package_id))
        assets = StrategyAssets(self.adapter, self.store, clock=self.clock,
                                capital_policy=self.runner.executor.capital_policy)
        data = StrategyData(
            assets,
            clock=self.clock,
            reference_provider=self.reference_provider,
            benchmark_provider=self.benchmark_provider,
        )
        instance = AlpacaInstance(self.root, view.binding(), package_id, spec,
            None, self.runner, data, clock=self.clock)
        try:
            strategy = self.load(package_id)
            allocation = instance.allocation(account)
            allocation['capital'] = self.store.allocation_basis(account.account_id, owner)['capital']
            execution = AlpacaDecisionExecution(self.runner.executor, assets, spec,
                                               view.binding(), allocation, clock=self.clock)
            instance.runtime = InstanceDecisionRuntime(strategy, view, execution, allocation=allocation)
        except (StrategyPackageError, StrategyAssetIneligible) as error:
            instance.state.update(state='PACKAGE_BLOCKED', reason=str(error))
        return instance

    @property
    def capital(self):
        return self.runner.executor.capital

    def pending_commitments(self, account_id, *, include_blocked_reductions=True):
        # Capital transfers retain blocked commitments; risk admission defers their
        # increases until the reduction phase can run and admission is repeated.
        pending = self.store.unprepared_buy_owners(
            account_id, include_blocked_reductions=include_blocked_reductions)
        for owner, view in self.views.items():
            if owner in pending or view.binding()['account_id'] != account_id:
                continue
            active = view.snapshot()['active']
            if active is None:
                continue
            execution = (self.native[owner].runtime.adapter if owner in self.native else AlpacaDecisionExecution)
            for receipt in view.outstanding(active):
                if self.store.plan(execution.plan_id(receipt)) is None:
                    pending.add(owner)
                    break
        return dict.fromkeys(pending)

    @property
    def symbols(self):
        symbols = {symbol for instance in self.instances.values() if instance.runtime is not None
                   for symbol in instance.spec.symbols}
        symbols.update(symbol for native in self.native.values() for symbol in native.strategy.spec.symbols)
        symbols.update(symbol for symbol, in self.store.db.execute(
            'SELECT DISTINCT symbol FROM portfolio_claims WHERE account=?',
            (self.adapter.read_account_details().account_id,)))
        return tuple(sorted(symbols))

    def corporate_actions(self, session, account_id):
        first = self.store.db.execute('SELECT MIN(session) FROM portfolio_plans WHERE account=?',
                                      (account_id,)).fetchone()[0]
        since = min(first or session, session)
        announcements = read_announcements(self.adapter.http, since=since, until=session)
        receipts = self.adapter.read_corporate_activities(after=since + 'T00:00:00Z')
        return CorporateReceiptJournal(self.store, account_id).reconcile_account(
            self.runner.executor, announcements=announcements, receipts=receipts)

    def _instance_service(self, instance, service, at, *, spec=None):
        spec = instance.spec if spec is None else spec
        if spec.schedule.get('phase_policy') is None:
            return service
        from .market_data.client import MarketDataClient
        from .market_data.service import MarketDataService
        phase = service.calendar.phase_at(at).phase
        feeds = spec.data.get('phase_feeds', {})
        live_feed = feeds.get(phase, service.client.feed)
        def client(feed):
            original = service.client
            return MarketDataClient(original.credentials, feed=feed, request=original.request,
                                    timeout=original.timeout, attempts=original.attempts, now=original.now)
        history_feed = spec.data.get('history_feed', service.history_client.feed)
        routed = MarketDataService(client(live_feed), service.cache, service.calendar,
                                   history_client=client(history_feed))
        routed.stream_path = self.root / 'market-stream.sqlite3'
        routed.phase_history_feeds = dict(spec.data.get('phase_history_feeds', {}))
        routed.phase_history_clients = {phase: client(feed)
                                       for phase, feed in routed.phase_history_feeds.items()}
        return routed

    def market_demand(self, calendar, at, *, default_feed):
        phase = calendar.phase_at(at).phase
        regular = phase == 'REGULAR'
        symbols = set()
        self._feed_conflicts = set()
        feed, history_feed = default_feed, default_feed
        if regular:
            symbols.update(symbol for owner, native in self.native.items() if owner not in self._retired
                           for symbol in native.strategy.spec.symbols)
            symbols.update(symbol for owner, instance in self.instances.items()
                           if owner not in self._retired and instance.runtime is not None
                           and instance.spec.schedule.get('phase_policy') is None
                           for symbol in instance.spec.symbols)
        for owner, instance in self.instances.items():
            if (owner in self._retired or instance.runtime is None
                    or instance.spec.schedule.get('phase_policy') is None):
                continue
            if phase not in instance.spec.schedule['phase_policy']['decision_phases']:
                continue
            live = instance.spec.data.get('phase_feeds', {}).get(phase)
            history = instance.spec.data.get('phase_history_feeds', {}).get(phase)
            if live is None or history is None or symbols and (live != feed or history != history_feed):
                self._feed_conflicts.add(instance.binding['instance_id'])
                instance.state.update(state='PREPARATION_INCOMPLETE', reason='MARKET_FEED_DEMAND_CONFLICT')
                continue
            feed, history_feed = live, history
            symbols.update(instance.spec.symbols)
        return tuple(sorted(symbols)), feed, history_feed

    def _tick_instance(self, owner, instance, service, at, account):
        base_service = service
        view, controller = self.views[owner], self.controllers[owner]
        controller.adapter.market_service = base_service
        controller.adapter.market_service_for_spec = lambda spec: self._instance_service(
            instance, base_service, at, spec=spec)
        phase_policy = instance.spec.schedule.get('phase_policy')
        phase = base_service.calendar.phase_at(at).phase if phase_policy is not None else None
        gated = (owner in self._feed_conflicts
                 or phase_policy is not None and phase not in phase_policy['decision_phases'])
        if gated:
            instance.recover(base_service, None, reconcile_only=True)
        else:
            service = self._instance_service(instance, base_service, at)
            if instance.runtime is not None:
                instance.runtime.adapter.bind_market(service, instance.data)
        if view.pending() is not None or view.activation_callback() is not None:
            outstanding = view.outstanding(instance.package_id)
            if outstanding and (instance.runtime is None or gated):
                return instance
            for receipt in outstanding:
                instance.runtime.adapter.execute(receipt)
                view.acknowledge(receipt)
            snapshot = controller.step()
            if view.pending() is not None or view.activation_callback() is not None:
                instance.state.update(state='SWITCHING', switch=snapshot['switch'])
                return instance
            if snapshot['active'] != instance.package_id or instance.runtime is None:
                instance = self._bind(owner, snapshot['active'], account)
                controller.adapter.instance = instance
        phase_policy = instance.spec.schedule.get('phase_policy')
        phase = base_service.calendar.phase_at(at).phase if phase_policy is not None else None
        if (owner in self._feed_conflicts
                or phase_policy is not None and phase not in phase_policy['decision_phases']):
            if not gated:
                instance.recover(base_service, None, reconcile_only=True)
            if owner not in self._feed_conflicts:
                instance.state.update(state='WAITING_EVENT')
            return instance
        service = self._instance_service(instance, base_service, at)
        if instance.runtime is not None:
            instance.runtime.adapter.bind_market(service, instance.data)
        if instance.runtime is None:
            snapshot = view.snapshot()
            if snapshot['previous'] is not None and not view.outstanding(instance.package_id):
                view.rollback('PACKAGE_BLOCKED', expected_active=instance.package_id)
            return instance
        required_feed = (service.client.feed if phase_policy is not None
                         else instance.spec.data.get('feed'))
        if required_feed is not None and required_feed != service.client.feed:
            instance.state.update(state='PREPARATION_INCOMPLETE',
                                  reason='strategy requires its declared Alpaca feed: ' + required_feed)
            return instance
        instance.tick(service, at, account)
        return instance

    def tick(self, service, window, at, facts):
        from zoneinfo import ZoneInfo
        from factorlab.trading.capital_cli import process_command
        service.cache = self.cache
        if self.store.portfolio_risk.config(facts.account_id) is None:
            account = self.adapter.recover()
        else:
            account = self.runner.reconcile_account(facts.account_id)
        if self.financing is not None:
            self.state['financing'] = self.financing.tick(account, account.observed_at)
        blocked = self.corporate_actions(at.astimezone(ZoneInfo('America/New_York')).date().isoformat(),
                                         facts.account_id)
        if not blocked:
            process_command(self.capital, facts.account_id, operating_errors=(AlpacaError,))
        retired = {owner for owner in self.views if self.store.capital_balance(facts.account_id, owner)[3]}
        self._retired = retired
        for owner, view in self.views.items():
            if owner in retired:
                self.state['instances'][owner] = {'state': 'RETIRED'}
                continue
            if owner not in self.instances and owner not in self.native:
                pending = view.pending()
                package = view.snapshot()['active'] or (pending['new'] if pending else None)
                if package is not None:
                    self.attach(owner, package, account)
        self.runner.executor.enforce_portfolio_risk(facts.account_id, account=account)
        for owner, native in tuple(self.native.items()):
            if owner in retired:
                continue
            if service.client.feed != 'iex':
                raise ValueError('original V69 input provenance requires IEX')
            affected = set(native.strategy.spec.symbols) & blocked.keys()
            if affected:
                native.state.update(state='PREPARATION_INCOMPLETE',
                                    reason={symbol: blocked[symbol] for symbol in affected})
            else:
                native.tick(service, window, at, facts)
            if native.handed_off:
                self.native.pop(owner)
                native.close()
                continue
            self.state['instances'][owner] = dict(native.state)
        for owner, instance in tuple(self.instances.items()):
            if owner in retired:
                continue
            affected = set(instance.spec.symbols) & blocked.keys()
            if affected:
                instance.state.update(state='PREPARATION_INCOMPLETE',
                                      reason={symbol: blocked[symbol] for symbol in affected})
                self.state['instances'][owner] = dict(instance.state)
                continue
            instance = self._tick_instance(owner, instance, service, at, account)
            self.state['instances'][owner] = dict(instance.state)
        blocked_states = {'PREPARATION_INCOMPLETE', 'PREVIOUS_TASK_RECONCILIATION_REQUIRED',
                          'WAITING_PACKAGE_ACTIVATION', 'SWITCHING', 'PACKAGE_BLOCKED',
                          'STRATEGY_FAILED', 'WAITING_MODEL_EFFECTIVE'}
        blocked_instances = sorted(owner for owner, state in self.state['instances'].items()
                                   if state['state'] in blocked_states)
        self.state['state'] = 'BLOCKED_INSTANCES' if blocked_instances else 'RUNNING'
        self.execution.update(state=self.state['state'], blocked_instances=blocked_instances)

    def report(self):
        from dataclasses import asdict
        account_id = self.adapter.read_account_details().account_id
        reports = {}
        for owner, view in self.views.items():
            row = self.store.db.execute(
                'SELECT id FROM portfolio_plans WHERE account=? AND strategy=? ORDER BY rowid DESC LIMIT 1',
                (account_id, owner)).fetchone()
            reports[owner] = dict(binding=view.binding(), deployment=view.snapshot(),
                state=self.state['instances'].get(owner),
                cash=self.store.cash(account_id, owner), positions=self.store.holdings(account_id, owner),
                task=None if row is None else row[0],
                accounting=None if row is None else asdict(self.runner.report(row[0])))
        return reports

    def close(self):
        for strategy in self.loaded.values():
            strategy.close()
        for native in self.native.values():
            native.close()
        for view in self.views.values():
            view.close()
        self.deployments.close()
        self.store.close()
