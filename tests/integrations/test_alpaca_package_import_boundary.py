"""Generic package hosts do not import specific research strategy producers."""
import subprocess
import sys
from pathlib import Path


def test_package_host_has_no_project_strategy_imports():
    source = str(Path(__file__).resolve().parents[2] / 'src')
    code = f'''import sys
sys.path.insert(0, {source!r})
import factorlab.integrations.alpaca.strategy_instances
import factorlab.integrations.alpaca.benchmark_data
assert not any(name.startswith((
    'factorlab.strategies.v69', 'factorlab.strategies.v179',
    'factorlab.strategies.qlib_blend_ridge', 'factorlab_research',
    'factorlab.integrations.alpaca.cloud_execution',
)) for name in sys.modules)
'''
    subprocess.run([sys.executable, '-I', '-c', code], check=True)
