import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest



from factorlab.integrations import runtime_capacity as capacity


@pytest.mark.parametrize('free,met', [(19_999_999_999, False), (20_000_000_000, True)])
def test_filesystem_target_uses_local_available_bytes(monkeypatch, free, met):
    monkeypatch.setattr(capacity.shutil, 'disk_usage',
                        lambda _: SimpleNamespace(total=64_000_000_000,
                                                  used=64_000_000_000 - free, free=free))
    result = capacity.filesystem_metrics(Path('/'))
    assert result['available_bytes'] == free
    assert result['available_target_bytes'] == 20_000_000_000
    assert result['available_target_met'] is met


def test_alpaca_unit_collects_from_overridden_state_root(tmp_path, monkeypatch):
    root = tmp_path / 'r01-return'
    root.mkdir()
    (root / 'health.json').write_text(json.dumps(dict(pid=123, heartbeat='now', starts=2, mode='EXECUTE')))
    with sqlite3.connect(root / 'runtime.sqlite3') as db:
        db.execute('CREATE TABLE events(value)')
    collected = {}
    def snapshot(**kwargs):
        collected.update(kwargs)
        return dict(observed_at=100, boot_id='a', cpu_ticks=[0] * 10,
                    swap_in_pages=0, swap_out_pages=0, oom_kill=0, databases=[])
    monkeypatch.setattr(capacity, 'snapshot', snapshot)
    monkeypatch.setenv('FACTORLAB_ALPACA_STATE_ROOT', str(root))
    monitor = tmp_path / 'monitoring'
    monkeypatch.setattr('sys.argv', ['runtime_capacity.py', 'snapshot', '--alpaca', '--monitor-dir', str(monitor)])
    capacity.main()
    assert collected['pids'] == [123]
    assert collected['databases'] == [root / 'runtime.sqlite3']
    row = json.loads((monitor / 'capacity-samples.jsonl').read_text())
    assert row['runtime'] == dict(heartbeat='now', pid=123, starts=2, mode='EXECUTE')
    unit = (Path(__file__).parents[1] / 'deploy/systemd/factorlab-alpaca-paper-health.service').read_text()
    assert 'ExecStopPost=/opt/factorlab-alpaca/current/venv/bin/python -m factorlab.integrations.runtime_capacity snapshot --alpaca --monitor-dir /var/lib/factorlab-alpaca-paper/monitoring' in unit
    assert 'ReadWritePaths=/var/lib/factorlab-alpaca-paper/monitoring' in unit
    assert 'StateDirectory=factorlab-alpaca-paper/monitoring' in unit


def test_snapshot_descendant_hwm_and_sqlite(tmp_path):
    proc = tmp_path / 'proc'
    proc.mkdir()
    (proc / 'meminfo').write_text('MemTotal: 1024 kB\nMemAvailable: 200 kB\nSwapTotal: 100 kB\nSwapFree: 90 kB\n')
    (proc / 'vmstat').write_text('pswpin 2\npswpout 3\noom_kill 0\n')
    (proc / 'stat').write_text('cpu 10 0 5 80 5 0 0 0 0 0\n')
    (proc / 'loadavg').write_text('0.10 0.20 0.30 1/50 123\n')
    boot = proc / 'sys/kernel/random'
    boot.mkdir(parents=True)
    (boot / 'boot_id').write_text('boot-a')
    for pid, children, hwm in ((10, '12', 100), (11, '', 900)):
        root = proc / str(pid)
        task = root / 'task' / str(pid)
        task.mkdir(parents=True)
        (task / 'children').write_text(children)
        (root / 'status').write_text(f'VmRSS: 50 kB\nVmHWM: {hwm} kB\n')
        (root / 'smaps_rollup').write_text('Pss: 40 kB\n')
        (root / 'schedstat').write_text('10000 2000 30\n')
    spawning_thread = proc / '10/task/100'
    spawning_thread.mkdir()
    (spawning_thread / 'children').write_text('11')
    database = tmp_path / 'state.sqlite3'
    with sqlite3.connect(database) as db:
        db.execute('CREATE TABLE data(value)')
    cgroups = tmp_path / 'cgroups'
    group = cgroups / 'system.slice/runtime.service'
    group.mkdir(parents=True)
    for name, value in (('memory.current', '70000'), ('memory.peak', '95000'),
                        ('memory.swap.current', '12000'), ('memory.events', 'oom 0\noom_kill 0\n'),
                        ('memory.stat', 'anon 30000\nfile 40000\npgmajfault 7\n'),
                        ('cpu.stat', 'usage_usec 5000\nnr_throttled 2\nthrottled_usec 300\n')):
        (group / name).write_text(value)
    for pid in (10, 11):
        (proc / str(pid) / 'cgroup').write_text('0::/system.slice/runtime.service\n')
    pressure = proc / 'pressure'
    pressure.mkdir()
    (pressure / 'memory').write_text('some avg10=0.77 avg60=0.50 avg300=0.28 total=12345\n'
                                    'full avg10=0.72 avg60=0.47 avg300=0.26 total=12000\n')
    result = capacity.snapshot(proc, pids=[10], databases=[database], cgroup_root=cgroups)
    assert result['load_average'] == [0.1, 0.2, 0.3]
    assert result['processes'][0]['scheduler'] == dict(runtime_ns=10000, runqueue_wait_ns=2000, timeslices=30)
    assert result['mem_total_kib'] == 1024
    assert result['pressure']['memory']['some'] == dict(avg10=.77, avg60=.50, avg300=.28, total=12345)
    assert result['processes'][0]['cgroup'] == {
        'path': '/system.slice/runtime.service', 'memory.current': 70000,
        'memory.peak': 95000, 'memory.swap.current': 12000,
        'memory.events': {'oom': 0, 'oom_kill': 0},
        'memory.stat': {'anon': 30000, 'file': 40000, 'pgmajfault': 7},
        'cpu.stat': {'usage_usec': 5000, 'nr_throttled': 2, 'throttled_usec': 300}}
    assert result['processes'][1]['cgroup'] == result['processes'][0]['cgroup']
    assert [(p['role'], p['peak_rss_kib']) for p in result['processes']] == [('parent', 100), ('worker', 900)]
    assert result['databases'][0]['page_count'] == 2
    assert result['azure_cpu_credits']['status'] == 'UNKNOWN'


@pytest.mark.parametrize('suffix', [b'', b'\n', b'\n{truncated', b'\n[]\ninvalid\n'])
def test_latest_capacity_record_ignores_partial_tail(tmp_path, suffix):
    path = tmp_path / 'capacity.jsonl'
    expected = {'message': '跨块' * 40000, 'observed_at': 2}
    path.write_bytes(b'{"observed_at":1}\n' + json.dumps(expected, ensure_ascii=False).encode() + suffix)
    assert capacity.latest_capacity_sample(path) == expected
    path.write_bytes(b'')
    assert capacity.latest_capacity_sample(path) is None
    path.unlink()
    assert capacity.latest_capacity_sample(path) is None


def test_latest_capacity_open_extent_survives_rotation_and_append(tmp_path, monkeypatch):
    path = tmp_path / 'capacity.jsonl'
    path.write_bytes(b'{"observed_at":1}\n')
    original_open = Path.open

    class AppendingReader:
        def __init__(self, stream):
            self.stream = stream
        def __enter__(self):
            return self
        def __exit__(self, *args):
            self.stream.close()
        def seek(self, offset, whence=0):
            position = self.stream.seek(offset, whence)
            if whence == 2:
                with original_open(path, 'ab') as writer:
                    writer.write(b'{"observed_at":2}\n')
            return position
        def read(self, size):
            return self.stream.read(size)

    monkeypatch.setattr(Path, 'open', lambda self, *a, **kw: AppendingReader(original_open(self, *a, **kw)))
    assert capacity.latest_capacity_sample(path) == {'observed_at': 1}
    monkeypatch.setattr(Path, 'open', original_open)
    path.replace(tmp_path / 'old.jsonl')
    path.write_bytes(b'{"observed_at":3}\n')
    assert capacity.latest_capacity_sample(path) == {'observed_at': 3}
    path.write_bytes(b'{broken')
    assert capacity.latest_capacity_sample(path) is None


def test_database_discovery_prunes_restores_and_other_instances(tmp_path):
    for relative in ('active.sqlite3', 'nested/market.sqlite3', 'restore/private.sqlite3',
                     'snapshot/private.sqlite3', 'other/private.sqlite3',
                     '.restore-drill-fixture/private.sqlite3'):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    (tmp_path / 'restore/restore-quarantine.json').write_text('{}')
    (tmp_path / 'snapshot/backup-manifest.json').write_text('{}')
    (tmp_path / 'other/health.json').write_text('{}')
    assert capacity.discover_databases(tmp_path) == [tmp_path / 'active.sqlite3', tmp_path / 'nested/market.sqlite3']


def test_bounded_collection_and_boot_safe_deltas(tmp_path):
    first = dict(observed_at=100, boot_id='a', cpu_ticks=[10, 0, 5, 80, 5, 0, 0, 0, 50, 0],
                 swap_in_pages=1, swap_out_pages=2, oom_kill=0,
                 databases=[dict(path='state', page_count=10, freelist_count=4, db_bytes=40960)])
    second = dict(first, observed_at=160, cpu_ticks=[20, 0, 10, 160, 10, 0, 0, 0, 100, 0],
                  swap_in_pages=3, swap_out_pages=5, oom_kill=1,
                  databases=[dict(path='state', page_count=10, freelist_count=2, db_bytes=40960)])
    capacity.record_capacity(first, tmp_path)
    capacity.record_capacity(second, tmp_path)
    rows = [json.loads(line) for line in (tmp_path / 'capacity-samples.jsonl').read_text().splitlines()]
    assert rows[0]['interval'] == {'status': 'BASELINE'}
    interval = rows[1]['interval']
    assert interval['cpu_busy_ratio'] == .15
    assert interval['swap_in_pages_delta'] == 2
    assert interval['swap_out_pages_delta'] == 3
    assert interval['oom_kill_delta'] == 1
    assert interval['databases'][0]['freelist_count_delta'] == -2
    assert interval['databases'][0]['page_count_delta'] == 0
    assert capacity.interval_metrics(second, dict(second, boot_id='b')) == {'status': 'BASELINE'}
    assert capacity.interval_metrics(first, dict(second, swap_in_pages=0)) == {'status': 'COUNTER_DISCONTINUITY'}
    assert capacity.interval_metrics(first, dict(second, observed_at=99)) == {'status': 'COUNTER_DISCONTINUITY'}
    capacity.record_capacity(dict(second, observed_at=100 + 10 * 86400, boot_id='b'), tmp_path)
    assert len((tmp_path / 'capacity-samples.jsonl').read_text().splitlines()) == 1
