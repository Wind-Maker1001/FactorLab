import asyncio
import json
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from offline_dispatch import dispatch
from soak_summary import _host_summary
from test_external_execution import session
from test_synthetic_orders import Host, setup


class DispatchContext(TestCase):
    def test_independent_observations(self):
        for slow, fast in [('stock', 'perp'), ('perp', 'stock')]:
            with self.subTest(slow=slow), TemporaryDirectory() as tmp, ExitStack() as stack:
                root = Path(tmp)
                strategies, ticks, wire, adapter, _ = setup(root, slow, 'lost')
                interrupted = stack.enter_context(Host(root, slow, strategies, adapter=adapter))
                other, normal, _ = session(root, fast)
                hosts = {slow: interrupted, fast: stack.enter_context(other)}
                env = dict(workload=2, slots=13, stride={slow: 2, fast: 1}, synthetic_start=60,
                           synthetic_step=15, interval=1, recover_every=100)
                path = root / 'samples.jsonl'
                path.write_text(json.dumps(dict(kind='start', offset=0)) + '\n')
                clock = 0
                last = -1
                snapshots = {}

                async def until(deadline):
                    nonlocal clock
                    clock = 5 if deadline == 4 else deadline

                def quotes(asset, now):
                    if asset == fast:
                        return normal
                    if now == 90:
                        raise ConnectionError
                    if now == 150:
                        interrupted.pause('B', now)
                    return ticks

                def observe(event, before):
                    nonlocal last
                    now = event['time']
                    index = (now - 60) // 15
                    markets = {}
                    for asset, status in event['markets'].items():
                        account = hosts[asset].portfolio.account
                        detail = event['dispatch'][asset]
                        if asset == slow and now == 180:
                            del detail['observation']
                        if asset == slow and now == 210:
                            del detail['obligations']
                        markets[asset] = dict(status=status, simulation_id=account.simulation_id,
                                              paused=account.state['A'].get('paused', False),
                                              decision_time=account.decision_time, dispatch=detail)
                    with path.open('a') as log:
                        print(json.dumps(dict(kind='sample', index=index, time=now, missed=index-last-1,
                                              markets=markets, seconds=.1, lateness=0)), file=log)
                    last = index
                    report = _host_summary(root, env, False)['markets']
                    snapshots[now] = report[slow].get('last_obligations')
                    healthy = report[fast]['last_obligations']
                    self.assertEqual((healthy['time'], healthy['mark_time'], healthy['decision_time']), (now, now, now))
                    self.assertEqual(healthy['simulation_id'], other.portfolio.account.simulation_id)
                    self.assertEqual(healthy['pending'], {})
                    self.assertEqual(healthy['paused_instances'], [])

                due = {a: range(60, 255, step * 15) for a, step in env['stride'].items()}
                selected = {a: {t: {'A'} if a == slow and t == 60 else set() for t in times}
                            for a, times in due.items()}
                asyncio.run(dispatch(hosts, start=60, slots=13, interval=15, due=due, instance_due=selected,
                                     quotes=quotes, clock=lambda: clock, until=until, wall_interval=1, observe=observe))
                lost = snapshots[90]
                self.assertEqual(lost['simulation_id'], interrupted.portfolio.account.simulation_id)
                self.assertEqual((lost['status'], lost['time'], lost['mark_time'], lost['decision_time']),
                                 ('feed_disconnected', 90, 60, 60))
                self.assertEqual((lost['cursor'], lost['tail']), (2, 2))
                self.assertNotIn(120, snapshots)
                self.assertEqual(snapshots[135], lost)
                recovered = snapshots[150]
                self.assertEqual((recovered['status'], recovered['mark_time'], recovered['decision_time']),
                                 ('no_decision', 150, 60))
                self.assertEqual(recovered['paused_instances'], ['B'])
                self.assertEqual(recovered['control'], 'RUNNING')
                self.assertEqual(recovered['pending']['X-60']['status'], 'UNKNOWN')
                self.assertEqual(recovered['reserved'], '200.10' if slow == 'stock' else '66.78')
                self.assertNotIn('paused_instances', snapshots[180])
                self.assertNotIn('mark_time', snapshots[180])
                self.assertEqual(snapshots[180]['pending'], recovered['pending'])
                self.assertIsNone(snapshots[210])
                self.assertIsNone(snapshots[225])
                self.assertEqual(snapshots[240]['paused_instances'], ['B'])
                self.assertEqual(wire.accepted, {'X-60'})
                rows = [json.loads(line) for line in path.read_text().splitlines()]
                rows[-1]['markets'][slow]['dispatch']['simulation_id'] = other.portfolio.account.simulation_id
                path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
                with self.assertRaisesRegex(ValueError, slow + ' simulation identity mismatch'):
                    _host_summary(root, env, False)
