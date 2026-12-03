"""Declarative private-source staging never executes delivered code."""
import pytest

from factorlab.strategies.signal_import import import_signal_source


def test_staging_changes_only_selected_copy(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    original = 'raise RuntimeError("not executable during import")\nPOOL = "expanded"\n'
    (source / 'entry.py').write_text(original, encoding='utf-8')
    (source / 'ledger.csv').write_text('private', encoding='utf-8')
    destination = import_signal_source(private_source=source, source_files=['entry.py'],
        signal_module='entry', destination=tmp_path / 'staged', transformations=[dict(
            file='entry.py', old='POOL = "expanded"', new='POOL = "configured"')])
    assert (destination / 'entry.py').read_text(encoding='utf-8') == original.replace('expanded', 'configured')
    assert (source / 'entry.py').read_text(encoding='utf-8') == original
    assert not (destination / 'ledger.csv').exists()
    with pytest.raises(FileExistsError):
        import_signal_source(private_source=source, source_files=['entry.py'],
                             signal_module='entry', destination=destination)


def test_changed_source_layout_fails_before_destination_creation(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'entry.py').write_text('VALUE = 1\nVALUE = 1\n', encoding='utf-8')
    destination = tmp_path / 'staged'
    with pytest.raises(ValueError, match='exactly once'):
        import_signal_source(private_source=source, source_files=['entry.py'], signal_module='entry',
            destination=destination, transformations=[dict(file='entry.py', old='VALUE = 1', new='VALUE = 2')])
    assert not destination.exists()
