from threading import Barrier, get_ident

from test_demo_incremental_recovery_f12 import (
    MutableClock, FakeTransport, make_adapter, seed_historical_order, archive_seeded_orders,
)


def test_archive_audit_parallel_reads_preserve_owner_thread_consumption(tmp_path, monkeypatch):
    clock = MutableClock()
    fake = FakeTransport()
    adapter = make_adapter(tmp_path / 'protocol.sqlite', fake, clock)
    try:
        for index in range(4):
            seed_historical_order(adapter, fake, key=f'archived-{index}', order_id=index + 1)
        archive_seeded_orders(adapter, clock)
        owner = get_ident()
        barrier = Barrier(4, timeout=5)
        request = adapter.client.request
        consume = adapter._rest_order
        network_threads, consumed = [], []

        def read(method, path, parameters=None, **options):
            if path == '/fapi/v1/order':
                assert get_ident() != owner
                assert set(parameters) == {'symbol', 'origClientOrderId'}
                network_threads.append(get_ident())
                barrier.wait()
            return request(method, path, parameters, **options)

        def confirm(raw, client_id):
            assert get_ident() == owner
            consumed.append(client_id)
            return consume(raw, client_id)

        monkeypatch.setattr(adapter.client, 'request', read)
        monkeypatch.setattr(adapter, '_rest_order', confirm)
        summary = adapter.audit_history(force=True, audit_batch_size=4)
        assert len(set(network_threads)) == 4
        assert set(consumed) == {f'archived-{index}' for index in range(4)}
        assert summary['rolling_orders_audited'] == 4
        assert adapter.recovery_status()['history_audit_status'] == 'OK'
    finally:
        adapter.store.close()
