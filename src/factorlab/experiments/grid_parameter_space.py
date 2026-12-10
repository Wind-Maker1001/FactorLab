"""Exact static-grid economic definition serialization.

Legacy GridConfig validates endowed inventory in integer strategy units rather
than quantity_unit-scaled units. This limits supported endowed exposure; larger
requested inventories remain explicit rejections, not relaxed capital ceilings.
"""
from dataclasses import asdict
import json
from pathlib import Path

from factorlab.research.grid_simulation.scan import build_configuration


def describe(config):
    """Return the complete economic definition, with exact decimals as strings."""
    return {
        'grid': asdict(config.grid),
        'rules': {key: str(value) for key, value in asdict(config.rules).items()},
        **{key: str(getattr(config, key))
           for key in ('capital', 'fee_rate', 'slippage', 'capacity')},
    }




def load_base(path):
    """Read a frozen batch definition or the existing grid-tail study JSON."""
    raw = json.loads(Path(path).read_text(encoding='utf-8'))
    definition = {key: raw[key] for key in ('grid', 'rules', 'capacity')}
    definition['capital'] = raw.get('capital', '1000')
    for key in ('fee_rate', 'slippage'):
        definition[key] = raw[key] if key in raw else raw['costs'][key]
    return build_configuration(definition)


# Range entries are lower/upper percentage distances from the frozen price.












