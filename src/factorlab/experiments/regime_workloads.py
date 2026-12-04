"""Bind frozen regime studies to explicitly submitted immutable partitions."""
import json
from pathlib import Path

from factorlab.experiments.research_tasks import version_input_root


def study_inputs(inputs):
    spec = json.loads(Path(inputs['definition']).read_text(encoding='utf-8'))
    return spec, version_input_root(inputs, spec['data_version'], spec['symbols'])


def run_regime_optimization(inputs, output, *, workers=1, output_level='summary'):
    from factorlab.experiments.regime_optimization_study import portable, run_study
    _, data_root = study_inputs(inputs)
    summary = run_study(data_root, inputs['definition'], Path(output) / 'study',
                        workers=workers, output_level=output_level)
    return portable(dict(entry='regime_optimization', **summary))
