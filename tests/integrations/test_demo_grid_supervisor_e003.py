import json

from test_binance_demo_grid_network import network_grid
from test_binance_demo_network import wired
from test_demo_grid_supervisor import calibrated_worker

from factorlab.integrations.binance_futures_trading import demo_grid_supervisor as module


def test_publications_reuse_projections_without_caching_next_round(calibrated_worker, monkeypatch):
    run, state, _, _ = calibrated_worker
    counts = dict(consumer=0, metrics=0, storage=0)
    health = []
    original_metrics = module.worker_metrics
    original_storage = module._safe_storage_metrics
    original_write = module._write_health_json

    def metrics(*args):
        counts['metrics'] += 1
        return original_metrics(*args)

    def storage(*args, **kwargs):
        counts['storage'] += 1
        return original_storage(*args, **kwargs)

    def write(path, payload, **kwargs):
        health.append(payload)
        original_write(path, payload, **kwargs)

    monkeypatch.setattr(module, 'worker_metrics', metrics)
    monkeypatch.setattr(module, '_safe_storage_metrics', storage)
    monkeypatch.setattr(module, '_write_health_json', write)

    def rounds(supervisor, state):
        worker = supervisor.feed
        original_status = worker.consumer.status

        def status():
            counts['consumer'] += 1
            return original_status()

        monkeypatch.setattr(worker.consumer, 'status', status)
        before = dict(counts)
        original_age = worker._account_age_seconds()
        for index in range(2):
            if index:
                state.seconds += 20
                worker.control.request('PAUSED')
                worker.pause('STALE_ACCOUNT')
                worker.on_pause()
            supervisor.report(json.dumps(dict(reason=worker.reason)))
            assert counts == dict(consumer=before['consumer'] + index + 1,
                                  metrics=before['metrics'] + index + 1,
                                  storage=before['storage'] + index + 1)
            snapshot = health[-1]
            assert snapshot['heartbeat_at'] >= health[-2]['heartbeat_at']
            if index:
                assert snapshot['desired'] == 'PAUSED'
                assert snapshot['reason'] == 'STALE_ACCOUNT'
                assert not snapshot['account_recovered']
                assert snapshot['account_age_seconds'] is None
                assert snapshot['positions'] is None
                assert snapshot['equity'] is None
                assert snapshot['grid']['reason'] == 'RECONCILE_REQUIRED'
                assert snapshot['safety_events']['STALE_ACCOUNT'] == 1

        # A standalone read must acquire new projections and measure age now.
        worker.account_recovered = True
        fresh = worker.health_snapshot()
        assert fresh['account_age_seconds'] >= original_age + 20
        assert counts['consumer'] == before['consumer'] + 3
        assert counts['metrics'] == before['metrics'] + 3

    assert run(rounds) == 0
    # Startup, both reports, standalone read, and final publication all remain live.
    assert counts['metrics'] == 5
    assert counts['storage'] == 5
    assert len(health) == 4
    assert health[-1]['status'] == 'EXITED'
    assert not health[-1]['grid']['running']
