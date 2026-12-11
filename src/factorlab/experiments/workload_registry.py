"""Research workload contracts supplied by trusted installed distributions."""
from dataclasses import dataclass, field
from importlib import metadata
import re
from types import MappingProxyType
from typing import Callable, Mapping


@dataclass(frozen=True)
class Workload:
    """One definition shared by validation, admission and worker execution.

    Callbacks receive resolved inputs only after public input-path validation.
    Admission returns the existing normalized task resource parameters; execute
    returns the existing research report. Requirements identify pinned worker
    distributions, independently of public optional-dependency extras.
    """
    parameters: frozenset[str]
    defaults: Mapping
    validate_parameters: Callable
    input_contract: Callable
    validate_inputs: Callable
    admit: Callable
    execute: Callable
    requirements: tuple[str, ...]
    public_extras: tuple[str, ...] = ()
    devices: tuple[str, ...] = ('cpu',)
    comparison_capability: str = 'UNSUPPORTED'
    description: Mapping = field(default_factory=dict)

    def __post_init__(self):
        object.__setattr__(self, 'parameters', frozenset(self.parameters))
        object.__setattr__(self, 'defaults', MappingProxyType(dict(self.defaults)))
        object.__setattr__(self, 'description', MappingProxyType(dict(self.description)))


def installed_workloads():
    """Load named definitions; reject ambiguous installed providers."""
    from factorlab.experiments.research_tasks import ENTRIES

    workloads = {}
    for entry in metadata.entry_points(group='factorlab.workloads'):
        supplied = entry.load()()
        for name, workload in supplied.items():
            if not isinstance(name, str) or not name or not isinstance(workload, Workload):
                raise ValueError('Invalid installed workload definition')
            if name in ENTRIES:
                raise ValueError('Installed workload shadows a public entry: ' + name)
            if name in workloads:
                raise ValueError('Duplicate installed workload: ' + name)
            if workload.devices != ('cpu',):
                raise ValueError('Installed workload execution currently requires the local CPU lane')
            if any(not re.fullmatch(r'[A-Za-z0-9_.-]+==[A-Za-z0-9_.+!-]+', requirement)
                   for requirement in workload.requirements):
                raise ValueError('Workload worker requirements must be pinned distributions')
            workloads[name] = workload
    return MappingProxyType(workloads)
