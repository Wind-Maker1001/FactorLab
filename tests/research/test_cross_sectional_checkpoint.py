import json

import pytest

from factorlab.research.cross_sectional_checkpoint import append_journal, load_completed, read_attempts


def test_original_summaries_survive_and_partial_tail_is_not_committed(tmp_path):
    data = b'{"id":"a","net_return":0.1}\n{"id":"unfinished"'
    path = tmp_path/'validation-attempts.jsonl'
    path.write_bytes(data)
    rows, tail = read_attempts(path)
    assert list(rows) == ['a']
    assert tail == b'{"id":"unfinished"'
    assert path.read_bytes() == data
    (tmp_path/'validation-resume.jsonl').write_text(json.dumps(dict(id='b'))+'\n')
    rows, fragments = load_completed(tmp_path)
    assert list(rows) == ['a', 'b']
    assert fragments == {'validation-attempts.jsonl': tail}


def test_duplicate_committed_identity_is_rejected(tmp_path):
    for name in ('validation-attempts.jsonl', 'validation-resume.jsonl'):
        (tmp_path/name).write_text('{"id":"a"}\n')
    with pytest.raises(ValueError, match='repeated across journals'):
        load_completed(tmp_path)


def test_corrupted_committed_record_is_not_silently_skipped(tmp_path):
    path = tmp_path/'validation-attempts.jsonl'
    path.write_bytes(b'broken\n')
    with pytest.raises(json.JSONDecodeError):
        read_attempts(path)


def test_resume_appends_fresh_segment_after_interrupted_resume(tmp_path):
    original = tmp_path/'validation-resume.jsonl'
    data = b'{"id":"a"}\n{"id":"unfinished"'
    original.write_bytes(data)
    segment = append_journal(tmp_path)
    assert segment.name == 'validation-resume-0001.jsonl'
    segment.write_text('{"id":"b"}\n')
    assert append_journal(tmp_path) == segment
    rows, fragments = load_completed(tmp_path)
    assert set(rows) == {'a', 'b'}
    assert fragments == {'validation-resume.jsonl': b'{"id":"unfinished"'}
    assert original.read_bytes() == data
