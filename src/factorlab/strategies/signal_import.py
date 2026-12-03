"""Stage an explicitly declared private runtime closure without executing it."""
from pathlib import Path

from .signal_package import _source_closure


def import_signal_source(*, private_source, source_files, signal_module, destination,
                         transformations=()):
    """Copy allowlisted resources and apply exact, bounded compatibility edits.

    Transformations name a relative file, exact source text and replacement text.
    Every source text must occur exactly once. The original delivery is unchanged.
    """
    payload = _source_closure(private_source, source_files, signal_module)
    for edit in transformations:
        key = 'private_signal/' + edit['file']
        text = payload[key].decode('utf-8')
        if not edit['old'] or text.count(edit['old']) != 1:
            raise ValueError('source transformation must match exactly once: ' + edit['file'])
        payload[key] = text.replace(edit['old'], edit['new']).encode('utf-8')
    target = Path(destination)
    target.mkdir(parents=True, exist_ok=False)
    for name, data in payload.items():
        relative = name.removeprefix('private_signal/')
        path = target / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return target
