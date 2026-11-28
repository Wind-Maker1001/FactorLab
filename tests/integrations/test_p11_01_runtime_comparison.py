"""Paired-runtime replay must match both sides and the original decision journal."""
import sqlite3

import pytest

from factorlab.trading.storage import dumps
from tools.p11_01_compare_runtime_decisions import compare


def journal(root):
    with sqlite3.connect(root / 'deployments.sqlite3') as db:
        db.execute('CREATE TABLE instance_deployment(instance_id TEXT,active TEXT)')
        db.execute('CREATE TABLE instance_decisions(instance_id TEXT,version TEXT,result TEXT)')
        db.execute("INSERT INTO instance_deployment VALUES ('owner','package')")
        for count in range(3):
            receipt = dict(event=dict(event_id=str(count)),
                           decision=dict(kind='target_weights', targets={'F': '0'},
                                         state=dict(count=count)))
            db.execute('INSERT INTO instance_decisions VALUES (?,?,?)',
                       ('owner', 'package', dumps(receipt)))


@pytest.mark.parametrize('failure', ['replacement', 'journal', 'none'])
def test_comparison_rejects_runtime_or_original_receipt_divergence(tmp_path, monkeypatch, failure):
    journal(tmp_path)
    expected = [dict(kind='target_weights', targets={'F': '0'}, state=dict(count=count))
                for count in (1, 2)]
    calls = []

    def replay(command, *, input, text, timeout):
        calls.append(command[0])
        if failure == 'journal' or failure == 'replacement' and command[0] == 'new':
            return dumps([dict(item, state=dict(count=99)) for item in expected])
        return dumps(expected)

    monkeypatch.setattr('tools.p11_01_compare_runtime_decisions.subprocess.check_output', replay)
    if failure == 'none':
        assert compare(tmp_path, 'old', 'new')[0]['compared_decisions'] == 2
    else:
        with pytest.raises(ValueError, match='original receipt' if failure == 'journal' else 'paired runtime'):
            compare(tmp_path, 'old', 'new')
    assert calls == ['old', 'new']
    with sqlite3.connect(tmp_path / 'deployments.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM instance_decisions').fetchone()[0] == 3
