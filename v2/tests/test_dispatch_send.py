import asyncio
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from offline_dispatch import dispatch
from test_synthetic_orders import Host, setup
from test_external_execution import session


def schedule(host, ticks, start=60, slots=1):
    asset = host.portfolio.account.asset
    times = range(start, start + 60 * slots, 60)
    clock = 0

    async def until(t):
        nonlocal clock
        clock = t

    result = asyncio.run(dispatch({asset: host}, start=start, slots=slots, interval=60,
        due={asset: times}, instance_due={asset: {t: {'A'} if t == 60 else set() for t in times}},
        quotes=lambda *_: ticks, clock=lambda: clock, until=until))
    return [(e['time'], e['markets'][asset]) for e in result['events']]


class DispatchSend(unittest.TestCase):
    def test_old_unknown(self):
        for asset in ('stock', 'perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                root = Path(tmp)
                strategies, ticks, wire, adapter, _ = setup(root, asset, 'lost')
                with Host(root, asset, strategies, adapter=adapter) as host:
                    with self.assertRaises(TimeoutError):
                        host.tick(60, ticks)
                    self.assertEqual(host.portfolio.account.pending['X-60']['status'], 'UNKNOWN')
                    for error in (TimeoutError, ConnectionError):
                        with patch.object(wire, 'reports', side_effect=error('reports')):
                            with self.assertRaisesRegex(error, 'reports'):
                                schedule(host, ticks, 120)

    def test_transport_and_reopen(self):
        for asset in ("stock", "perp"):
            for mode in ("lost", "unreceived", "late", "replay"):
                with self.subTest(asset=asset, mode=mode), TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    strategies, ticks, wire, adapter, _ = setup(root, asset, "lost")
                    wire.send = Mock(wraps=wire.send)
                    if mode == "unreceived":
                        wire.send.side_effect = TimeoutError
                    if mode == "late":
                        wire.mode = "ok"
                        original = wire.send

                        def lose(request):
                            original(request)
                            raise ConnectionError

                        wire.send = Mock(side_effect=lose)
                    with Host(root, asset, strategies, adapter=adapter) as host:
                        if mode == "replay":
                            with patch.object(adapter, "attempt", side_effect=InterruptedError):
                                with self.assertRaises(InterruptedError):
                                    host.tick(60, ticks)
                        self.assertEqual(schedule(host, ticks, slots=2), [(60, "unknown"), (120, "no_decision")])
                        order = host.portfolio.account.pending["X-60"]
                        self.assertEqual(order["status"], "UNKNOWN")
                        if mode != "unreceived":
                            self.assertEqual(json.loads((root / "X-60").read_text()), order["attempt"])
                        else:
                            self.assertFalse(wire.accepted)
                    with Host(root, asset, strategies, adapter=adapter) as host:
                        self.assertEqual(host.portfolio.account.pending["X-60"], order)
                        if mode == "late":
                            ack = dict(wire.scope, oid="X-60", symbol="X", kind="accept", accepted_at=60,
                                       remote="X-remote" if asset == "stock" else 1, delivery=1)
                            wire.reports = lambda after: [ack][after:]
                        schedule(host, ticks, 180)
                        self.assertEqual(host.portfolio.account.pending["X-60"]["status"],
                                         "LIVE" if mode == "late" else "UNKNOWN")
                        wire.send.assert_called_once()

    def test_unrelated_failures(self):
        for asset in ("stock", "perp"):
            for error in (TimeoutError, ConnectionError):
                for source in ("strategy", "storage"):
                    with self.subTest(asset=asset, error=error, source=source), TemporaryDirectory() as tmp:
                        root = Path(tmp)
                        if source == "strategy":
                            strategies, ticks, wire, adapter, _ = setup(root, asset, "ok")
                            strategies["A"] = (1, Mock(side_effect=error(source)))
                            host = Host(root, asset, strategies, adapter=adapter)
                        else:
                            host, ticks, wire = session(root, asset)
                            host.portfolio._adapter._record = Mock(side_effect=error(source))
                        with host, self.assertRaisesRegex(error, source):
                            schedule(host, ticks)
