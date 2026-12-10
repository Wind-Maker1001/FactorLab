"""Differential target, selection, and immutable freeze regressions."""
import pandas as pd
import pytest

from factorlab.portfolio.construction import compare_targets, rank_valid
from factorlab.dataset.identity import verify_binding
from factorlab.research.cross_sectional_checkpoint import commit_records as _commit
from factorlab.research.cross_sectional_checkpoint import load_completed
from factorlab.dataset.identity import file_hash


def test_full_path_and_preceding_hour_are_part_of_validation():
    index = pd.date_range('2025-01-01', periods=5, freq='h', tz='UTC')
    old = pd.DataFrame([[.4, -.4], [.4, 0], [.4, 0], [.4, -.4], [.4, -.4]], index=index, columns=['A', 'B'])
    new = pd.DataFrame([[.4, -.4]]*5, index=index, columns=old.columns)
    beta = pd.DataFrame([[1., 2.]]*5, index=index, columns=old.columns)
    changed, rows = compare_targets(old, new, beta, k=1, signed=True,
        windows={'validation': [index[2].isoformat(), index[4].isoformat()]})
    assert changed.tolist() == [False, True, True, False, False]
    before = next(r for r in rows if r['version'] == 'old' and r['period'] == 'validation')
    after = next(r for r in rows if r['version'] == 'new' and r['period'] == 'validation')
    assert before['changed_dates'] == 2
    assert before['shortage_dates'] == [index[1].isoformat(), index[2].isoformat()]
    assert before['max_abs_net'] == .4
    assert after['max_abs_net'] == 0
    assert after['max_abs_beta'] == .4


def test_ranking_rejects_default_and_residuals_with_id_tie_break():
    def row(identity, value, liquidated=True, default=False):
        return dict(id=identity, net_return=value, fully_liquidated=liquidated, default=default)
    records = [row('b', .1), row('default', 10, default=True), row('a', .1),
               row('residual', 20, liquidated=False), row('c', -.1)]
    assert [r['id'] for r in rank_valid(records, 2)] == ['a', 'b']


def test_binding_detects_changed_external_input(tmp_path):
    source = tmp_path/'input'
    source.write_text('original')
    binding = {str(source): file_hash(source)}
    verify_binding(binding)
    source.write_text('changed')
    with pytest.raises(ValueError, match='frozen input changed'):
        verify_binding(binding)


def test_journal_recovers_to_disjoint_segment(tmp_path):
    (tmp_path/'validation-resume.jsonl').write_bytes(b'{"id":"done"}\n{"id":')
    _commit(tmp_path, [dict(id='next', net_return=.1)])
    completed, fragments = load_completed(tmp_path)
    assert set(completed) == {'done', 'next'}
    assert fragments == {'validation-resume.jsonl': b'{"id":'}




def test_axis_mismatch_is_not_silently_aligned():
    old = pd.DataFrame([[.4, -.4]], columns=['A', 'B'])
    new = old[['B', 'A']]
    with pytest.raises(ValueError, match='axes differ'):
        compare_targets(old, new, old, k=1, signed=True, windows={})
