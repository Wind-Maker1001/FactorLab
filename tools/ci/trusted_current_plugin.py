"""Importable trusted selector bootstrap for controller and local xdist workers."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys

source = Path(__file__).with_name('current_validation.py')
spec = importlib.util.spec_from_file_location(
    '_factorlab_trusted_current', source, submodule_search_locations=[str(source.parent)])
plugin = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = plugin
spec.loader.exec_module(plugin)
raw = Path(os.environ['FACTORLAB_CURRENT_PLAN']).read_bytes()
if hashlib.sha256(raw).hexdigest() != os.environ['RISK_SHA256']:
    raise ValueError('current execution risk plan issuer digest mismatch')
plugin.TRUSTED_SPEC = json.loads(raw)['sharding']
plugin.validation_layers.ROOT = Path.cwd()

pytest_plugins = [plugin.__name__]
