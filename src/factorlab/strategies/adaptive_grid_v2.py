"""Native adaptive grids driven by V2 observations and authoritative owner projections."""
from datetime import timedelta
from decimal import Decimal
import json

from factorlab.trading import Market, OrderEvent, OrderStatus
from factorlab.trading.contracts import OrderExecution
from factorlab.trading.realtime import identity
from factorlab.trading.storage import decode, dumps
from .grid_execution import GridAccount
from .grid_restore import restore_grid
from .protocol import DecisionV2, StrategySpecV2


class AdaptiveGridV2:
    def __init__(self, deployment, spec, *, lifecycle=False):
        self.lifecycle = lifecycle
        self.deployment = dict(deployment)
        spec = dict(spec, capital=dict(spec['capital'], requested=Decimal(spec['capital']['requested'])))
        self.spec = StrategySpecV2(**spec)
        kind = deployment['r10_strategy']
        if (kind not in {'B_FUNDING_SENSITIVE_GRID', 'C_VOL_ADAPTIVE_GRID'}
                or self.spec.market != Market.BINANCE_USDM.value
                or self.spec.decision_kind != 'orders' or len(self.spec.symbols) != 1
                or self.spec.schedule != dict(kind='interval', interval_seconds=3600)
                or not {'closed_bar', 'order_event'} <= set(self.spec.data['data_types'])):
            raise ValueError('adaptive grid requires an hourly single-symbol USD-M orders declaration')
        if kind == 'B_FUNDING_SENSITIVE_GRID' and 'funding_settlement' not in self.spec.data['data_types']:
            raise ValueError('funding grid requires settled funding observations')
        if kind == 'C_VOL_ADAPTIVE_GRID' and len(deployment['warmup_closes']) < deployment['vol_policy']['vol_window_hours'] + 1:
            raise ValueError('volatility grid requires its frozen warmup window')

    def describe(self):
        return self.spec

    def migrate_state(self, state, from_version):
        return state

    def _engine(self, event, generation=0, deployment=None):
        values = dict(self.deployment if deployment is None else deployment)
        engine_key = (event['binding']['instance_id'], event['context']['package_id'])
        if generation:
            engine_key += (generation,)
        values.update(deployment_id='dg' + identity(engine_key)[:30], account_id=event['binding']['account_id'],
            instrument_id=self.spec.symbols[0], market=Market.BINANCE_USDM,
            initial_equity=Decimal(event['allocation']['capital']))
        values['rules'] = {key: Decimal(value) for key, value in values['rules'].items()}
        values['rules'].update(event['context']['grid_rules'][self.spec.symbols[0]])
        if values['r10_strategy'] == 'B_FUNDING_SENSITIVE_GRID':
            values['funding_events'] = []
        return restore_grid(values)

    def decide(self, event, state):
        symbol = self.spec.symbols[0]
        context = event['context']
        binding_values = (event['binding'], context['package_id'], self.deployment)
        binding = identity(binding_values + (True,)) if self.lifecycle else identity(binding_values)
        cycle = dict(state.get('cycle', dict(generation=0, deployment=dumps(self.deployment),
            exit_attempts=0, exit_bar=None, reason=None)))
        grid = self._engine(event, cycle['generation'], decode(json.loads(cycle['deployment'])))
        if state:
            if state['binding'] != binding:
                raise ValueError('adaptive grid checkpoint binding changed')
            grid.restore_decision_checkpoint(decode(json.loads(state['grid'])))
        account = GridAccount(**context['grid_accounts'][symbol])
        execution = context['execution']
        native_to_client = execution['native_to_client']
        funding = dict(state.get('funding', {}))
        if self.deployment['r10_strategy'] == 'B_FUNDING_SENSITIVE_GRID':
            for observation in event['symbols'][symbol]['history'].get('funding_settlement', []):
                payload = observation['payload']
                key = payload['event_id']
                value = dumps((observation['effective_at'], payload['mark_price'],
                               payload['funding_rate'], observation['source']))
                if key in funding and funding[key] != value:
                    raise ValueError('settled funding identity changed')
                funding[key] = value
            events = sorted((tuple(decode(json.loads(value))) for value in funding.values()), key=lambda value: value[0])
            grid._all_funding_events = events
            grid._all_funding_times = [value[0] for value in events]
            if event['data_type'] == 'closed_bar':
                start = event['event_time'] - timedelta(hours=grid.funding_policy.lookback_hours)
                if not events or events[0][0] > start or events[-1][0] <= start:
                    return DecisionV2('orders', state=dict(binding=binding,
                        grid=dumps(grid.decision_checkpoint()), funding=funding,
                        **({'cycle': dict(cycle, reason='WAITING_FUNDING_HISTORY')} if self.lifecycle else {})))
        if event['data_type'] == 'order_event':
            payload = dict(event['symbols'][symbol]['observations']['order_event']['payload'])
            payload['execution_activities'] = tuple(
                OrderExecution(**activity) for activity in payload.get('execution_activities', ()))
            client_to_native = {client: native for native, client in native_to_client.items()}
            payload['client_order_id'] = client_to_native[payload['client_order_id']]
            if self.lifecycle and not grid._owns(payload['client_order_id']):
                return DecisionV2('orders', state=state)
            grid.confirm(OrderEvent(**payload), account, delivery=grid.delivery + 1)
        elif event['data_type'] == 'closed_bar':
            bar = event['symbols'][symbol]['observations']['closed_bar']['payload']
            value = dict(id=identity(event['event_id']), time=bar['closed_at'].replace(tzinfo=None).isoformat(),
                price=bar['close'], close=bar['close'], high=bar['high'], low=bar['low'], volume=0,
                completed_bar=True, source_bar=bar)
            if (self.lifecycle and grid.closed_for_limit_exit and not grid.active
                    and account.inventory == 0 and account.reconciled and account.committed == 0):
                previous = grid.deployment()
                price = float(bar['close'])
                config = previous['config']
                half_width = (config['upper'] - config['lower']) / (config['upper'] + config['lower'])
                previous['config'] = dict(config, lower=price * (1-half_width),
                    upper=price * (1+half_width), initial_price=price, initial_inventory=0)
                if previous['r10_strategy'] == 'C_VOL_ADAPTIVE_GRID':
                    previous['warmup_closes'] = [*grid.close_history, price]
                cycle = dict(generation=cycle['generation'] + 1, deployment=dumps(previous),
                    exit_attempts=0, exit_bar=None, reason=None,
                    previous_terminal_reason=grid.reason)
                grid = self._engine(event, cycle['generation'], previous)
                if previous['r10_strategy'] == 'B_FUNDING_SENSITIVE_GRID':
                    grid._all_funding_events, grid._all_funding_times = events, [v[0] for v in events]
            grid.observe(value, account, delivery=grid.delivery + 1)
            if grid.pending_bar is not None:
                grid.complete_bar(delivery=grid.delivery + 1)
        else:
            raise ValueError('adaptive grid requires a bar or original order confirmation')
        submitted = set(native_to_client)
        withdrawn = [order.intent.client_order_id for order in grid.active
            if order.status is OrderStatus.NEW and order.intent.client_order_id in grid.cancellations
            and order.intent.client_order_id not in submitted]
        if withdrawn:
            grid.withdraw_unsubmitted(withdrawn, account, delivery=grid.delivery + 1)
        if self.lifecycle and grid.closed_for_limit_exit:
            self._limit_exit(grid, account, event, cycle)
        orders = tuple(order.intent for order in grid.active
            if order.status is OrderStatus.NEW and order.intent.client_order_id not in submitted
            and order.intent.client_order_id not in grid.cancellations)
        cancellations = tuple(dict(symbol=symbol, client_order_id=native_to_client[key])
            for key in sorted(grid.cancellations) if key in native_to_client)
        if funding:
            start = event['event_time'] - timedelta(hours=grid.funding_policy.lookback_hours)
            if grid.entry_time_utc is not None:
                start = min(start, grid.entry_time_utc)
            older = [(key, decode(json.loads(value))[0]) for key, value in funding.items()
                     if decode(json.loads(value))[0] < start]
            keep = max(older, key=lambda value: value[1])[0] if older else None
            funding = {key: value for key, value in funding.items()
                       if key == keep or decode(json.loads(value))[0] >= start}
        return DecisionV2('orders', orders=orders, cancellations=cancellations,
            state=dict(binding=binding, grid=dumps(grid.decision_checkpoint()), funding=funding,
                **({'cycle': cycle} if self.lifecycle else {})))

    def _limit_exit(self, grid, account, event, cycle):
        from .grid_limit_exit import plan_limit_exit
        cycle['reason'] = grid.reason
        if grid.active:
            if (event['data_type'] == 'closed_bar' and cycle['exit_bar'] != event['event_id']
                    and cycle['exit_attempts'] < 5):
                for order in grid.active:
                    key = order.intent.client_order_id
                    if key in grid.exit_orders and key not in grid.cancellations:
                        grid.cancel_exit(key, account, delivery=grid.delivery + 1)
            return
        if account.inventory == 0:
            cycle['reason'] = 'WAITING_NEXT_BAR_ROTATION'
            return
        if cycle['exit_attempts'] >= 5:
            cycle['reason'] = 'EXIT_RETRY_LIMIT_EXCEEDED'
            return
        exit_context = event['context']['grid_exits'][self.spec.symbols[0]]
        price, quantity, reason = plan_limit_exit(grid, account.inventory, exit_context['book'],
            exit_context['filters'], quote=exit_context['book']['askPrice'],
            max_quantity=exit_context['max_quantity'], max_notional=exit_context['max_notional'])
        cycle['reason'] = reason
        if reason is None:
            grid.propose_limit_exit(dict(price=price, quantity=quantity), account, delivery=grid.delivery + 1)
            cycle['exit_attempts'] += 1
            cycle['exit_bar'] = event['event_id']

