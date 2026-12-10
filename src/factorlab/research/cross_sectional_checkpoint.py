"""Recovery of committed economic summaries without overwriting original journals."""
import json
from pathlib import Path


def read_attempts(path):
    """Return unique committed records and an explicit uncommitted trailing fragment."""
    path = Path(path)
    if not path.exists():
        return {}, b''
    data = path.read_bytes()
    boundary = data.rfind(b'\n')+1
    committed, fragment = data[:boundary], data[boundary:]
    records = {}
    for line in committed.splitlines():
        row = json.loads(line)
        identity = row['id']
        if identity in records:
            raise ValueError(f'duplicate committed candidate: {identity}')
        records[identity] = row
    return records, fragment


def load_completed(root):
    """Original and resume journals have disjoint candidate ownership."""
    records = {}
    fragments = {}
    root = Path(root)
    names = ['validation-attempts.jsonl', 'validation-resume.jsonl']
    names.extend(path.name for path in sorted(root.glob('validation-resume-*.jsonl')))
    for name in names:
        loaded, fragment = read_attempts(root/name)
        duplicate = records.keys() & loaded.keys()
        if duplicate:
            raise ValueError(f'candidate repeated across journals: {sorted(duplicate)}')
        records.update(loaded)
        if fragment:
            fragments[name] = fragment
    return records, fragments


def append_journal(root):
    """Choose a writable segment without appending after an uncommitted fragment."""
    root = Path(root)
    path = root/'validation-resume.jsonl'
    segment = 0
    while path.exists():
        _, fragment = read_attempts(path)
        if not fragment:
            return path
        segment += 1
        path = root/f'validation-resume-{segment:04d}.jsonl'
    return path


def commit_records(root, records):
    journal = append_journal(root)
    with journal.open('a', encoding='utf-8') as stream:
        for record in records:
            stream.write(json.dumps(record, allow_nan=False)+'\n')
            stream.flush()

