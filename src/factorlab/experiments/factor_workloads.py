"""Registered cross-sectional studies use the existing frozen factor protocol."""
import json
from pathlib import Path

from factorlab.dataset.identity import file_hash
from factorlab.experiments.research_tasks import panel_input_root, relative_path
from factorlab.research.cross_sectional_data import load_public_panel
from factorlab.research.cross_sectional_workflow import freeze_contract, qualify, qualify_universe
from factorlab.research.cross_sectional_study import run_factor_study


def run_factor_research(parameters, inputs, output):
    """Execute a declared stage without constructing another factor engine."""
    data = panel_input_root(inputs)
    stage = parameters.get('stage', 'factors')
    output = Path(output) / 'study'
    if stage == 'qualify':
        qualify(data, output)
        return json.loads((output / 'summary.json').read_text(encoding='utf-8'))
    definition_path = Path(inputs['definition'])
    if stage == 'freeze':
        freeze_contract(data, definition_path, output)
        return json.loads((output / 'contract.json').read_text(encoding='utf-8'))
    contract = json.loads(definition_path.read_text(encoding='utf-8'))
    declared = {Path(value).resolve() for value in inputs.values()}
    for name, identity in contract['input_identity'].items():
        path = data / relative_path(name)
        if path.resolve() not in declared or file_hash(path) != identity:
            raise ValueError('Frozen factor input differs from declared data: ' + name)
    if stage == 'universe':
        qualify_universe(data, contract, output)
        return json.loads((output / 'summary.json').read_text(encoding='utf-8'))
    if stage != 'factors':
        raise ValueError('Unregistered factor research stage')
    summary = run_factor_study(load_public_panel(data), contract, output)
    return dict(entry='factor_research', stage=stage, status='COMPLETED',
                comparisons=len(summary), family_size=int(len(contract['factor_definitions']) *
                len(contract['factor_processing']['transforms']) *
                len(contract['factor_processing']['horizon_days']) * 3),
                historical_research_is_fresh_oos=False,
                evidence='study/summary.csv', output_level='summary')
