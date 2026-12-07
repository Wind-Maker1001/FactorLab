from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from factorlab.integrations.alpaca.strategy_runtime import AlpacaInstance
from factorlab.trading.contracts import OrderStatus


@pytest.mark.parametrize('at,expired', [
    ('2026-11-23T23:30:00-05:00', False),
    ('2026-11-24T00:30:00-05:00', False),
    ('2026-11-24T19:59:59-05:00', False),
    ('2026-11-24T20:00:00-05:00', True),
])
@pytest.mark.parametrize('reconcile_only', [False, True])
def test_original_day_order_survives_midnight_and_expires_at_twenty(tmp_path, at, expired, reconcile_only):
    now = datetime.fromisoformat(at).astimezone(timezone.utc)
    plan = dict(id='original', phase='WAITING', request=dict(account='paper', session='2026-11-24',
        owned=[], extended_hours=True, fill_phase_policy=dict(version='EXH_V1',
        allowed_phases=['OVERNIGHT', 'PRE_MARKET', 'REGULAR', 'POST_MARKET'])))
    calls = []
    child = dict(uncertain=False, record=NS(snapshot=NS(status=OrderStatus.SUBMITTED,
        intent=NS(client_order_id='same-order'))))

    def cancel(identity, client_id):
        calls.append(('cancel', identity, client_id))
        child['record'].snapshot.status = OrderStatus.CANCELED

    def abandon(identity):
        calls.append(('abandon', identity))
        plan['phase'] = 'ABANDONED'

    def expire(identity):
        calls.append(('expire', identity))
        cancel(identity, 'same-order')
        plan['phase'] = 'COMPLETE'
        return NS(phase='COMPLETE')

    runner = NS(report=lambda identity: calls.append(('report', identity)),
        reconcile_account=lambda account: calls.append(('reconcile', account)),
        store=NS(orders=lambda _: [child], plan=lambda _: plan),
        executor=NS(cancel=cancel, abandon=abandon, expire=expire),
        run_once=lambda identity, **kwargs: calls.append(('run', identity, kwargs)))
    data = NS(quotes=lambda *_, **__: {}, assets=NS(rules=lambda *_, **__: {}))
    instance = AlpacaInstance(tmp_path, {'instance_id': 'test'}, 'package', NS(execution=dict(fractional_quantities=False)),
        NS(recover=lambda: calls.append(('runtime',))), runner, data, clock=lambda: now)
    instance.plans = lambda: [plan]
    phase = NS(phase='OVERNIGHT' if pd.Timestamp(at).hour < 4 or pd.Timestamp(at).hour >= 20 else 'POST_MARKET',
        trading_date=pd.Timestamp('2026-11-24'), start=now, end=now)
    service = NS(calendar=NS(phase_at=lambda *_, **__: phase,
        day_bounds=lambda _: (pd.Timestamp('2026-11-23T20:00:00-05:00'),
                              pd.Timestamp('2026-11-24T20:00:00-05:00'))))
    instance.recover(service, pd.Timestamp('2026-11-24'), reconcile_only=reconcile_only)
    assert ('reconcile', 'paper') in calls
    if reconcile_only:
        assert not any(call[0] in {'run', 'runtime'} for call in calls)
    if expired:
        assert ('cancel', 'original', 'same-order') in calls
        assert ('expire', 'original') in calls
        assert not any(call[0] == 'run' for call in calls)
    else:
        assert not any(call[0] in {'cancel', 'abandon'} for call in calls)
        assert sum(call[0] == 'run' for call in calls) == (0 if reconcile_only else 1)
