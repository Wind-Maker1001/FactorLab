"""Timing samples require complete successful execution and exact JUnit coverage."""
import json
import xml.etree.ElementTree as ET

import pytest

from tools.ci.measure_timings import build, sample


def artifacts(root, seconds):
    for version in ('3.13', '3.14'):
        for shard in range(3):
            folder = root / f'extended-{version}-shard-{shard}' / 'current'
            folder.mkdir(parents=True)
            node = f'tests/test_{shard}.py::TestCase::test_value[param]'
            receipt = dict(status='PASS', exit_code=0, validation_inputs_unchanged=True,
                           github_run_id=root.name, subject_sha='subject', python=version,
                           platform='Windows-11', shard=shard, shard_count=3,
                           elapsed_seconds=seconds + 2)
            selection = dict(selected=[node], current=[
                f'tests/test_{i}.py::TestCase::test_value[param]' for i in range(3)])
            execution = dict(exit_code=0, collection_errors=[], report_errors=[],
                             started=[node], completed=[node], reports={node: dict(
                                 setup='passed', call='passed', teardown='passed')})
            for name, value in [('receipt', receipt), ('selection', selection),
                                ('execution', execution)]:
                (folder / f'{name}.json').write_text(json.dumps(value), encoding='utf-8')
            suite = ET.Element('testsuite')
            ET.SubElement(suite, 'testcase', classname=f'tests.test_{shard}.TestCase',
                          name='test_value[param]', time=str(seconds))
            ET.ElementTree(suite).write(folder / 'tests.xml')
    return root


def test_recent_samples_use_per_run_median_and_preserve_wall_time(tmp_path):
    roots = [artifacts(tmp_path / str(i), seconds) for i, seconds in enumerate((2, 8, 5))]
    result = build(roots)
    for version in ('3.13', '3.14'):
        table = result['versions'][version]
        assert table['module_seconds'] == {f'tests/test_{i}.py': 5 for i in range(3)}
        assert set(table['module_sample_count'].values()) == {3}
        assert [run[0]['elapsed_seconds'] for run in table['samples']] == [4, 10, 7]
        assert table['test_count'] == 3


@pytest.mark.parametrize('attack', ['missing_shard', 'duplicate_start', 'skip', 'missing_junit'])
def test_incomplete_timing_sources_rejected(tmp_path, attack):
    root = artifacts(tmp_path / 'run', 2)
    folder = root / 'extended-3.13-shard-0/current'
    if attack == 'missing_shard':
        (root / 'extended-3.13-shard-2').rename(root / 'omitted')
    elif attack == 'missing_junit':
        ET.ElementTree(ET.Element('testsuite')).write(folder / 'tests.xml')
    else:
        path = folder / 'execution.json'
        execution = json.loads(path.read_bytes())
        if attack == 'duplicate_start':
            execution['started'] *= 2
        else:
            next(iter(execution['reports'].values()))['call'] = 'skipped'
        path.write_text(json.dumps(execution), encoding='utf-8')
    with pytest.raises(ValueError):
        sample(root, '3.13')
