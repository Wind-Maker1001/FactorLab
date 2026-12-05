from types import SimpleNamespace

import pytest

from factorlab.errors import DataQualityError
from factorlab.integrations.binance_futures_trading.demo_supervisor import DemoSupervisor


@pytest.mark.parametrize('work,report_cost,expected', [(0.5, 0.25, 1.25), (3., 0.25, 0.)])
def test_normal_cadence_includes_recovery_delivery_and_publication(monkeypatch, work, report_cost, expected):
    from factorlab.integrations.binance_futures_trading import demo_supervisor as module

    elapsed, waits = [0.], []
    monkeypatch.setattr(module, 'monotonic', lambda: elapsed[0])

    def recover():
        elapsed[0] += work / 2

    def poll():
        elapsed[0] += work / 2
        return dict(bars=0, quotes=1)

    def report(_):
        elapsed[0] += report_cost

    feed = SimpleNamespace(poll=poll, pause=lambda _: None, status='RUNNING', reason=None,
                           interval='1m', watermarks=lambda: (None, None))
    supervisor = DemoSupervisor(feed, before_poll=recover, report=report)

    def wait(delay):
        waits.append(delay)
        supervisor.stop()

    monkeypatch.setattr(supervisor.stopped, 'wait', wait)
    supervisor.run()
    assert waits == [expected]


def test_failure_backoff_does_not_subtract_work_or_publication(monkeypatch):
    from factorlab.integrations.binance_futures_trading import demo_supervisor as module

    elapsed, waits = [0.], []
    monkeypatch.setattr(module, 'monotonic', lambda: elapsed[0])

    def poll():
        elapsed[0] += 3
        raise DataQualityError('unavailable')

    def report(_):
        elapsed[0] += 0.5

    feed = SimpleNamespace(poll=poll, pause=lambda _: None, status='PAUSED', reason='unavailable',
                           interval='1m', watermarks=lambda: (None, None))
    supervisor = DemoSupervisor(feed, report=report)

    def wait(delay):
        waits.append(delay)
        if len(waits) == 2:
            supervisor.stop()

    monkeypatch.setattr(supervisor.stopped, 'wait', wait)
    supervisor.run()
    assert waits == [2, 4]
