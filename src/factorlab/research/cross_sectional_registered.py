"""Registered CPU execution of pinned cross-sectional account replay bundles."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.dataset.identity import file_hash
from factorlab.research.cross_sectional_parallel import bounded_results, stage_inputs
from factorlab.research.cross_sectional_data import load_panel


def run_registered(definition_path, data_path, output, *, device, commit, workers=1,
                   output_level=None):
    """Execute a frozen JSON definition and hash-pinned NPZ panel.

    NPZ uses the existing multi-mechanism panel schema plus nanosecond
    ``target_timestamps`` and ``targets_<key>`` arrays. JSON ``replays`` supplies
    unique IDs, alphanumeric target keys, half-open windows and execution cases.
    Optional boolean ``capture_details`` retains account ledgers under the path's
    ordinal in ``captures/``; caller-supplied IDs never determine capture paths.
    This entry executes specified paths; it does not select or promote candidates.
    """
    if output_level not in (None, 'summary', 'standard', 'full'):
        raise ValueError('output_level must be summary, standard or full')
    definition = json.loads(Path(definition_path).read_text(encoding='utf-8'))
    if device != 'cpu':
        raise ValueError('Cross-sectional shared-account replay is CPU-only')
    if definition['status'] != 'FROZEN' or definition['data_sha256'] != file_hash(data_path):
        raise ValueError('Frozen definition and pinned research data required')
    if definition['code_commit'] != commit:
        raise ValueError('Cross-sectional replay freeze differs from installed source commit')
    if not 1 <= workers <= 16:
        raise ValueError('research worker count must lie in [1, 16]')
    output = Path(output)
    bars, funding = load_panel(data_path, definition)
    stage_inputs(output/'replay-inputs', bars, funding, definition['rules'], definition)
    target_root = output/'target-inputs'
    target_root.mkdir()
    paths = definition['replays']
    identities = [row['id'] for row in paths]
    if len(set(identities)) != len(identities) or not paths:
        raise ValueError('A nonempty unique replay identity registry is required')
    with np.load(data_path, allow_pickle=False) as data:
        index = pd.to_datetime(data['target_timestamps'], utc=True)
        np.save(target_root/'index.npy', index.as_unit('ns').asi8, allow_pickle=False)
        for key in sorted({row['target_key'] for row in paths}):
            if not isinstance(key, str) or not key.isalnum():
                raise ValueError('Target keys must be alphanumeric')
            values = data['targets_'+key]
            if values.shape != (len(index), len(definition['symbols'])):
                raise ValueError('Target shape differs from registered input axes')
            np.save(target_root/(key+'.npy'), values, allow_pickle=False)
    tasks = []
    for index, row in enumerate(paths):
        capture = row.get('capture_details', False)
        if type(capture) is not bool:
            raise ValueError('capture_details must be boolean')
        task = dict(input_root=str((output/'replay-inputs').resolve()),
                    target_root=str(target_root.resolve()), target_key=row['target_key'],
                    window=row['window'], case=row['case'], id=row['id'])
        if output_level is None:
            if capture:
                task['capture'] = str((output/'captures'/str(index)).resolve())
        else:
            task['output_level'] = output_level
            if output_level != 'summary':
                task['capture'] = str((output/'captures'/f'path-{index}').resolve())
        tasks.append(task)
    outcomes = {}
    for task, outcome in bounded_results(tasks, workers):
        outcomes[task['id']] = outcome
    report = dict(entry='multi_mechanism', stage='cross_sectional_replay', device='cpu',
        workers=workers, paths=[dict(id=identity, **outcomes[identity]) for identity in identities],
        historical_research_is_fresh_oos=False,
        candidate_selection='NONE_REGISTERED_REPLAY_BUNDLE_ONLY')
    (output/'cross-sectional-replays.json').write_text(json.dumps(report, indent=2))
    return report
