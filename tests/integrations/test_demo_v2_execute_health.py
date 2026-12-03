from copy import deepcopy
import json

import pytest

from factorlab.integrations.binance_futures_trading import demo_cloud_runtime
from test_demo_cloud_monitor import _make_health_payload


@pytest.mark.parametrize('fault', [
    None, 'READY', 'WAITING_DATA', 'STRATEGY_FAILED', 'empty', 'unknown',
    'account', 'market', 'budget', 'campaign', 'grid_enabled',
    'grid_effective', 'grid_running', 'stopped', 'pid',
])
def test_v2_health_requires_current_execution_evidence(tmp_path, monkeypatch, fault):
    now = 1_800_000_000.
    payload = _make_health_payload(now=now)
    payload['grid'].update(state='DISABLED', effective='RUNNING', running=True, live_bar=False)
    payload['campaign'] = {'enabled': True}
    payload['strategy_release'] = dict(active_protocol='V2_INSTANCES_ONLY',
        instance_runtime={str(i): {'state': 'RUNNING'} for i in range(4)})
    if fault in {'READY', 'WAITING_DATA', 'STRATEGY_FAILED'}:
        payload['strategy_release']['instance_runtime']['2']['state'] = fault
    elif fault == 'empty':
        payload['strategy_release']['instance_runtime'] = {}
    elif fault == 'unknown':
        payload['unknown_count'] = 1
    elif fault == 'account':
        payload['account_age_seconds'] = 5.1
    elif fault == 'market':
        payload['market_batch_age_seconds'] = 5.1
    elif fault == 'budget':
        payload['global_budget']['remaining_posts'] = 0
    elif fault == 'campaign':
        payload['campaign']['enabled'] = False
    elif fault == 'grid_enabled':
        payload['grid']['state'] = 'RUNNING'
    elif fault == 'grid_effective':
        payload['grid']['effective'] = 'PAUSED'
    elif fault == 'grid_running':
        payload['grid']['running'] = False
    elif fault == 'stopped':
        payload['desired'] = 'STOPPED'
    systemd = deepcopy(payload['systemd'])
    if fault == 'pid':
        systemd['main_pid'] += 1
    monkeypatch.setattr(demo_cloud_runtime, 'time', lambda: now)
    monkeypatch.setattr(demo_cloud_runtime, 'systemd_unit_state', lambda _: systemd)
    (tmp_path / 'cloud-health.json').write_text(json.dumps(payload))
    result, ready = demo_cloud_runtime.evaluate_health(tmp_path)
    assert ready is (fault is None)
    assert result['demo_execution_ready'] is (fault is None)
    assert result['dispatch_eligible'] is False
