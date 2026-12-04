"""Exercise installed-package host inputs; not runtime admission or exchange execution.

Run reference and freeze under baseline source in separate new directories, then
resume the frozen directory under candidate source. Compare reference/result.json
with frozen/result.json. All account/market observations are synthetic fixtures.
The decision runtime's execution adapter is a no-network sink. Its constructor is
not invoked: source/environment admission belongs to the separate paired proof.
"""
import argparse
import sys
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--source-root', type=Path, required=True)
parser.add_argument('--package', type=Path, required=True)
parser.add_argument('--evidence-dir', type=Path, required=True)
parser.add_argument('--mode', choices=['reference', 'freeze', 'resume', 'replay'], required=True)
parser.add_argument('--baseline-source-revision', required=True)
parser.add_argument('--candidate-source-revision', required=True)
args = parser.parse_args()
sys.path.insert(0, str(args.source_root.resolve()))
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import json
from types import SimpleNamespace
from factorlab.integrations.binance_futures_trading.demo_history_warmup import DemoHistoryWarmup
from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost
import factorlab.integrations.binance_futures_trading.demo_grid_context as grid_module
from factorlab.integrations.binance_futures_trading.demo_market_feed import SOURCE
from factorlab.integrations.binance_futures_trading.demo_strategy_context import DemoStrategyContext
from factorlab.strategies.decision_runtime import InstanceDecisionRuntime
from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.deployment_receipts import decode_receipt
from factorlab.strategies.loader import LoadedStrategy
from factorlab.strategies.protocol import V2
from factorlab.trading import Market, OrderStatus
from factorlab.trading.storage import PaperStore, dumps, decode
from factorlab.trading.strategy import ClosedBar

root = args.evidence_dir
if args.mode not in ('resume', 'replay'):
    root.mkdir(parents=True, exist_ok=False)
manifest = json.loads((args.package / 'manifest.json').read_text())
strategy = LoadedStrategy.from_strategy_package(args.package, trusted=True, demo_validation=True)
spec = strategy.spec
assert not spec.data.get('warmup_bars', 0)
assert not spec.data['historical_observations']
symbol, = spec.symbols
seconds = spec.schedule['interval_seconds']
assert seconds in (60, 3600)
now = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
clock = [now + timedelta(seconds=5)]
binding = dict(market=spec.market, account_id=spec.account_id, instance_id='host-proof',
               allocation_id='fixed-allocation', strategy_id=spec.strategy_id)
registry = DeploymentStore(root / 'deployment.sqlite3', demo_validation=True)
if args.mode not in ('resume', 'replay'):
    registry.register_instance(binding)
    with registry.atomic():
        registry.db.execute('UPDATE instance_deployment SET active=?,stable=? WHERE instance_id=?',
                            (manifest['package_id'], manifest['package_id'], binding['instance_id']))
view = registry.for_instance(binding['instance_id'])
store = PaperStore(root / 'host.sqlite3')
store.db.execute('CREATE TABLE IF NOT EXISTS demo_instance_bars(symbol,interval_seconds,closed_at,payload)')
store.db.execute('CREATE TABLE IF NOT EXISTS demo_instance_bar_revisions(symbol,interval_seconds,closed_at,identity,payload)')
store.db.execute('CREATE TABLE IF NOT EXISTS demo_instance_inputs(instance_id,package_id,event_id,payload)')
store.db.execute('CREATE TABLE IF NOT EXISTS demo_instance_outbox(payload,completed)')
runtime = object.__new__(InstanceDecisionRuntime)
runtime.strategy, runtime.store = strategy, view
runtime.package_id = manifest['package_id']
runtime.adapter = SimpleNamespace(execute=lambda receipt: None)
price = {'DOGEUSDT': D('.05559'), 'XRPUSDT': D('.5'), 'NVDAUSDT': D('150')}[symbol]
account = dict(inventory=D(0), available=D(10), equity=D(10), committed=D(0), turnover=D(0),
               account_id=spec.account_id, instrument_id=symbol, market=Market.BINANCE_USDM, reconciled=True)
context = dict(package_id=runtime.package_id, grid_accounts={symbol: account},
    grid_rules={symbol: dict(step_size=D('.01'), tick_size=D('.00001'), min_quantity=D('.01'), min_notional=D(5))},
    execution=dict(native_to_client={}))
funding = [dict(observed_at=now, effective_at=now-timedelta(hours=hours), source=SOURCE,
    payload=dict(event_id='fixture-settlement-'+str(hours), funding_rate=D('.00001'), mark_price=price))
    for hours in (25, 1)] if 'funding_settlement' in spec.data['data_types'] else []
host = object.__new__(DemoInstanceHost)
host.owner = SimpleNamespace(execution=SimpleNamespace(store=store), instances={'host-proof': (runtime, None)},
                             before_decision=lambda *a, **kw: True)
host.session = SimpleNamespace(_now=lambda: clock[0], status=lambda: {})
host.control = SimpleNamespace(desired=lambda: 'RUNNING')
host.runtime = SimpleNamespace(continuous_authorization=lambda: None, _get=lambda key: None)
host.instance_status = {}
host._allocation = lambda *a: dict(capital=D(10))
host.context = DemoStrategyContext(store)
host.owner.market_sources = SimpleNamespace(funding=lambda *a, **kw: [dict(value,
    kind='funding_settlement', event_id=value['payload']['event_id']) for value in funding])
host.confirmations = SimpleNamespace(replay_of=lambda *a: None)
host.warmup = DemoHistoryWarmup(host)
grid_module.grid_context = lambda *a: context

def bar(at, target=symbol):
    return ClosedBar(target, at-timedelta(seconds=seconds), at, price, price, price, price,
                     D(10), seconds, SOURCE)

def records():
    return [decode_receipt(view.db, row[0]) for row in view.db.execute(
        'SELECT result FROM instance_decisions WHERE instance_id=? ORDER BY rowid', ('host-proof',))]

if args.mode not in ('resume', 'replay'):
    host.collect_funding()
    assert host.warmup.ready('host-proof', runtime)
    host.warmup.step('host-proof', runtime)
    assert store.db.execute('SELECT count(*) FROM demo_history_warmup').fetchone()[0] == 0
    assert host.closed_bar(bar(now-timedelta(seconds=seconds)), historical=True) == {}
    assert records() == []
    wrong_interval = replace(bar(now), opened_at=now-timedelta(seconds=2*seconds), interval_seconds=2*seconds)
    assert host.closed_bar(wrong_interval) == {}
    assert records() == []
    first = host.closed_bar(bar(now))['host-proof']
    assert first is not None
    assert set(first['event']['symbols']) == {symbol}
    if funding:
        assert first['event']['symbols'][symbol]['history']['funding_settlement'] == funding
    event = decode(json.loads(dumps(first['event'])))
    event.update(event_id='fixture-owned-confirmation', data_type='order_event')
    orders = first['decision']['orders']
    native = orders[0].client_order_id if orders else 'unowned-fixture-native'
    context['execution']['native_to_client'][native] = 'fixture-client'
    event['context'] = decode(json.loads(dumps(context)))
    observation = dict(observed_at=clock[0], effective_at=clock[0], source='OFFICIAL_DEMO',
        payload=dict(client_order_id='fixture-client', exchange_order_id='fixture-exchange', status=OrderStatus.SUBMITTED,
            cumulative_filled_quantity=D(0), fill_price=None, event_time=clock[0], source='OFFICIAL_DEMO',
            event_id='fixture-original-report', cumulative_fee=D(0), cumulative_filled_notional=D(0)))
    event['symbols'][symbol]['observations']['order_event'] = observation
    event['symbols'][symbol]['history']['order_event'] = [observation]
    event['symbols'][symbol]['watermark'] = event['event_id']
    (root / 'frozen-input.json').write_text(dumps(event))
    (root / 'context.json').write_text(dumps(context))
    if args.mode == 'freeze':
        original = runtime.decide
        def interrupt(value, **kwargs):
            raise InterruptedError('after host durable freeze, before decision')
        runtime.decide = interrupt
        try:
            host.deliver('host-proof', event)
        except InterruptedError:
            pass
        else:
            raise AssertionError('interruption not reached')
        assert len(records()) == 1
        frozen, = store.db.execute('SELECT payload FROM demo_instance_inputs WHERE event_id=?', (event['event_id'],)).fetchone()
        assert frozen == dumps(event)
        print('frozen live input; first decision and original checkpoint durable')
else:
    event = decode(json.loads((root / 'frozen-input.json').read_text()))
    context = decode(json.loads((root / 'context.json').read_text()))
    if args.mode == 'resume':
        assert len(records()) == 1

if args.mode == 'replay':
    original_records = records()
    original_checkpoint = view.snapshot()['checkpoint']
    assert len(original_records) == 3
    receipt = host.deliver('host-proof', event)
    assert receipt == original_records[1]
    assert records() == original_records
    assert view.snapshot()['checkpoint'] == original_checkpoint
    (root / 'replay.json').write_text(dumps(dict(package_id=runtime.package_id,
        receipts=records(), checkpoint=original_checkpoint, no_duplicate_after_second_reopen=True)))
    print('second candidate reopen: original receipt; no duplicate decision or checkpoint change')

if args.mode in ('reference', 'resume'):
    before = view.snapshot()['checkpoint']
    receipt = host.deliver('host-proof', event)
    assert receipt is not None
    assert receipt['event'] == event
    count = len(records())
    checkpoint = view.snapshot()['checkpoint']
    assert host.deliver('host-proof', event) == receipt
    assert len(records()) == count and view.snapshot()['checkpoint'] == checkpoint
    clock[0] = now + timedelta(seconds=seconds+5)
    host.closed_bar(bar(now+timedelta(seconds=seconds)))
    # Exercise the existing Owner pending gate without inventing undeclared inputs.
    pending = dict(event, event_id='fixture-pending')
    count = len(records())
    host.owner.before_decision = lambda instance_id, **kw: instance_id != 'host-proof'
    assert host.deliver('host-proof', pending) is None
    assert len(records()) == count
    assert store.db.execute('SELECT count(*) FROM demo_instance_inputs WHERE event_id=?',
                            (pending['event_id'],)).fetchone()[0] == 0
    peer_id = ('9f2b272ef0cf96a2da7aafddf95a857b7bfbfabf6830c0e27c22b4011c679c2d'
               if symbol == 'NVDAUSDT' else
               '44268d884f53732c67bb8f5999970b1ca3cc7129d90c6e7bbe612ee1d2bf54d2')
    peer_strategy = LoadedStrategy.from_strategy_package(args.package.parent / peer_id,
        trusted=True, demo_validation=True)
    peer_spec = peer_strategy.spec
    peer_symbol, = peer_spec.symbols
    peer_binding = dict(binding, instance_id='peer-proof', strategy_id=peer_spec.strategy_id)
    registry.register_instance(peer_binding)
    with registry.atomic():
        registry.db.execute('UPDATE instance_deployment SET active=?,stable=? WHERE instance_id=?',
                            (peer_id, peer_id, 'peer-proof'))
    peer_view = registry.for_instance('peer-proof')
    peer_runtime = object.__new__(InstanceDecisionRuntime)
    peer_runtime.strategy, peer_runtime.store = peer_strategy, peer_view
    peer_runtime.package_id, peer_runtime.adapter = peer_id, runtime.adapter
    host.owner.instances['peer-proof'] = (peer_runtime, None)
    peer_account = dict(account, instrument_id=peer_symbol)
    peer_context = dict(package_id=peer_id, grid_accounts={peer_symbol: peer_account},
        grid_rules={peer_symbol: context['grid_rules'][symbol]}, execution=dict(native_to_client={}))
    grid_module.grid_context = lambda _, rt: peer_context if rt is peer_runtime else context
    peer_price = D('150') if peer_symbol == 'NVDAUSDT' else D('.5')
    peer_seconds = peer_spec.schedule['interval_seconds']
    peer_at = now + timedelta(seconds=seconds) if peer_seconds == 60 else now
    peer_bar = ClosedBar(peer_symbol, peer_at-timedelta(seconds=peer_seconds), peer_at,
        peer_price, peer_price, peer_price, peer_price, D(10), peer_seconds, SOURCE)
    peer_receipt = host.closed_bar(peer_bar)['peer-proof']
    assert peer_receipt is not None and set(peer_receipt['event']['symbols']) == {peer_symbol}
    assert len(records()) == count
    peer_checkpoint = peer_view.snapshot()['checkpoint']
    peer_strategy.close()
    peer_view.close()
    host.owner.before_decision = lambda *a, **kw: True
    result = dict(package_id=runtime.package_id,
        baseline_source_revision=args.baseline_source_revision,
        candidate_source_revision=args.candidate_source_revision,
        configuration=manifest['configuration'],
        requirements=manifest['requirements'], cases=[dict(name='live-frozen-reopen',
            frozen_payload=event, checkpoint_before_resume=before, receipts=records(),
            checkpoint=view.snapshot()['checkpoint'], second_resume_no_duplicate=True),
            dict(name='declared-history-boundary', warmup_absent=True, ready=True, step_noop=True,
                 historical_bar_stored_without_decision=True, mismatched_interval_not_delivered=True),
            dict(name='owner-pending-gate', no_input_or_decision_consumed=True,
                 other_symbol_continued=True, peer_receipt=peer_receipt, peer_checkpoint=peer_checkpoint)],
        scope='Host projection and durable decision replay only; no runtime admission or exchange dispatch')
    (root / 'result.json').write_text(dumps(result))
    print(json.dumps(dict(package_id=runtime.package_id, decisions=len(records()), interval_seconds=seconds)))
strategy.close()
view.close()
registry.close()
store.close()
