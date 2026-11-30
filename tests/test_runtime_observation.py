import copy
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    'runtime_observation', Path(__file__).parents[1] / 'tools/evidence/runtime_observation.py')
observation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(observation)


def fixture(end=30, step=10):
    capacity = [dict(observed_at=t, boot_id='boot', swap_in_pages=t,
                     swap_out_pages=t, oom_kill=0, processes=[])
                for t in range(0, end + 1, step)]
    health = [dict(observed_at=t, alive=True, ready=True, pid=1, starts=1,
                   restart_count=0, api_total_errors=t, version=1)
              for t in range(0, end + 1, step)]
    markets = {name: dict(capacity=copy.deepcopy(capacity), health=copy.deepcopy(health))
               for name in ('alpaca', 'binance')}
    metadata = dict(markets={name: dict(release='revision', boundaries=[])
                            for name in markets})
    return markets, metadata


def report(markets, metadata, end=30, gap=10):
    return observation.build_report(markets, metadata, start=0, end=end, as_of=end,
                                    max_gap_seconds=gap)


def test_normal_recovered_errors_do_not_reset_and_short_duration_pending():
    markets, metadata = fixture()
    markets['alpaca']['health'][1]['last_exception'] = 'network timeout; recovered'
    result = report(markets, metadata)
    assert result['observed_duration_seconds'] == 30
    assert result['remaining_72h_seconds'] == 72 * 3600 - 30
    assert result['production_acceptance'] == 'PENDING'
    assert result['economic_gate'] == 'PENDING'


@pytest.mark.parametrize('stream', ['health', 'capacity'])
def test_gap_breaks_joint_continuity(stream):
    markets, metadata = fixture()
    del markets['alpaca'][stream][1]
    result = report(markets, metadata)
    assert result['observed_duration_seconds'] == 10
    assert result['observed_covered_seconds'] == 10
    assert result['markets']['alpaca'][stream]['gaps']


@pytest.mark.parametrize('kind', ['release', 'maintenance'])
def test_explicit_boundaries_not_bridged(kind):
    markets, metadata = fixture()
    metadata['markets']['alpaca']['boundaries'] = [dict(at=15, kind=kind, reason='planned')]
    assert report(markets, metadata)['observed_duration_seconds'] == 10


@pytest.mark.parametrize('field,value', [('boot_id', 'new'), ('swap_in_pages', 0)])
def test_counter_boundaries_missing_not_zero(field, value):
    markets, metadata = fixture()
    markets['alpaca']['capacity'][2][field] = value
    result = report(markets, metadata)
    assert result['markets']['alpaca']['resources'][1]['counter_deltas']['swap_in_pages'] is None


def test_counter_reset_breaks_continuous_observation():
    markets, metadata = fixture()
    for row in markets['alpaca']['capacity'][2:]:
        row['swap_in_pages'] -= 20
    result = report(markets, metadata)
    assert result['observed_duration_seconds'] == 10
    assert result['observed_covered_seconds'] == 20
    assert result['markets']['alpaca']['capacity']['boundaries'][0]['fields'] == ['swap_in_pages_reset']


def test_missing_samples_and_counters_are_unknown():
    markets, metadata = fixture()
    del markets['alpaca']['capacity'][1]['oom_kill']
    result = report(markets, metadata)
    assert result['markets']['alpaca']['resources'][0]['counter_deltas']['oom_kill'] is None
    markets['alpaca']['health'] = []
    assert report(markets, metadata)['observed_duration_seconds'] == 0


def test_shared_cgroup_is_not_summed_per_process():
    markets, metadata = fixture()
    group = {'path': '/shared', 'memory.current': 100}
    markets['alpaca']['capacity'][1]['processes'] = [
        dict(pid=1, cgroup=group), dict(pid=2, cgroup=group)]
    result = report(markets, metadata)
    assert result['markets']['alpaca']['resources'][0]['cgroups'] == [group]


@pytest.mark.parametrize('field,value', [('pid', 2), ('starts', 2),
                                        ('restart_count', 1), ('strategy_release', 'new')])
def test_runtime_boundaries_break_continuity(field, value):
    markets, metadata = fixture()
    for row in markets['alpaca']['health'][2:]:
        row[field] = value
    assert report(markets, metadata)['observed_duration_seconds'] == 10


def test_monitor_schema_version_is_not_release_version():
    markets, metadata = fixture()
    markets['alpaca']['health'][1]['version'] = 2
    assert report(markets, metadata)['observed_duration_seconds'] == 30


def test_real_schemas_staggered_endpoints_and_missing_facts():
    markets, metadata = fixture()
    markets['alpaca']['health'] = [dict(heartbeat=t, healthy=True,
        account_recovered=True, revision='rev', pid=1, starts=1) for t in (1, 11, 21, 29)]
    markets['binance']['health'] = [dict(observed_at_utc=f'1970-01-01T00:00:{t:02d}+00:00',
        alive=True, ready=True, execute_healthy=True) for t in (2, 12, 22, 28)]
    result = report(markets, metadata)
    assert result['observed_duration_seconds'] == 26
    assert result['latest_joint_observed_at'] == 28
    assert result['trailing_unobserved_seconds'] == 2
    assert result['joint_evidence_stale'] is False
    del markets['alpaca']['health'][1]['account_recovered']
    assert report(markets, metadata)['observed_duration_seconds'] == 7


@pytest.mark.parametrize('field', ['pid', 'starts', 'revision'])
def test_capacity_runtime_identity_changes(field):
    markets, metadata = fixture()
    for i, row in enumerate(markets['alpaca']['capacity']):
        row['runtime'] = dict(pid=1, starts=1, revision='a', heartbeat=i)
        if i >= 2:
            row['runtime'][field] = 2
    assert report(markets, metadata)['observed_duration_seconds'] == 10


def test_shared_cgroup_sequential_reads_can_change():
    markets, metadata = fixture()
    markets['alpaca']['capacity'][1]['processes'] = [
        dict(cgroup={'path': '/shared', 'memory.current': 100}),
        dict(cgroup={'path': '/shared', 'memory.current': 110})]
    sample = report(markets, metadata)['markets']['alpaca']['resources'][0]
    assert sample['cgroups'] == [{'path': '/shared', 'memory.current': 110}]
    assert sample['cgroup_measurements']['/shared']['conflicting_snapshots'] is True
    assert sample['cgroup_measurements']['/shared']['measurement_span_seconds'] is None


def test_72_hours_never_implies_economic_acceptance():
    markets, metadata = fixture(72 * 3600, 3600)
    result = report(markets, metadata, 72 * 3600, 3600)
    assert result['remaining_72h_seconds'] == 0
    assert result['production_acceptance'] == 'PENDING'
