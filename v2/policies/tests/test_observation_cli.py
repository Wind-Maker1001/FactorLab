import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[2] / 'tools'
sys.path.insert(0, str(TOOLS))
import host_soak as soak
from fl2.host import Host


class ObservationCLI(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.source = self.root / 'source'
        self.snap = self.root / 'snapshot'
        self.target = self.root / 'restored'
        self.args = ['--slots', '5', '--interval', '1', '--stock-every', '2']
        self.env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(self.root), *sys.path]))
        (self.root / 'sitecustomize.py').write_text('''import os, sys
if os.getenv('INTERRUPT') == 'log':
    def audit(event, args):
        if event == 'open' and str(args[0]).endswith('samples.jsonl'):
            os._exit(72)
    sys.addaudithook(audit)
if os.getenv('INTERRUPT') == 'start':
    def trace(frame, event, arg):
        if event == 'call' and frame.f_code.co_name == 'emit' and frame.f_locals.get('record', {}).get('kind') == 'start':
            os._exit(71)
    sys.settrace(trace)
''', encoding='utf8')

        async def interrupted(*args, **kwargs):
            raise InterruptedError

        with patch.object(soak, 'dispatch', interrupted), patch.object(soak.time, 'time', return_value=1000), self.assertRaises(InterruptedError):
            asyncio.run(soak.run(self.source, 5, interval=1, stock_every=2))

    def fixture(self, stock, control=None):
        for asset, seconds in [('stock', stock), ('perp', [0, 60, 120, 180])]:
            with Host(self.source, asset, {owner:(1, soak.strategy) for owner in 'AB'}) as host:
                for sec in seconds:
                    self.assertTrue(host.tick(soak.EPOCH+sec, {'X': dict(price=100 if asset=='stock' else 100000, volume=5, tradable=True)}))
                if asset == 'stock' and control == 'pause':
                    host.pause('A', soak.EPOCH+61)
                if asset == 'stock' and control == 'stop':
                    host.portfolio.stop(soak.EPOCH+61)
        self.cli('simulation_backup.py', ['backup_observation', self.source, self.snap])

    def cli(self, script, args, code=0, interrupt=''):
        result = subprocess.run([sys.executable, '-B', TOOLS/script, *args], text=True, capture_output=True,
                                env=dict(self.env, INTERRUPT=interrupt), timeout=15)
        self.assertEqual(result.returncode, code, result.stderr)
        return result

    def restore(self, code=0, interrupt='', extra=()):
        return self.cli('host_soak.py', [self.target, *self.args, '--backup', self.snap, *extra], code, interrupt)

    def test_off_grid(self):
        self.fixture([0, 61])
        self.assertIn('outside schedule', self.restore(1).stderr)
        self.assertFalse(self.target.exists())

    def test_wrong_due(self):
        self.fixture([0, 60])
        self.assertIn('outside schedule', self.restore(1).stderr)
        self.assertFalse(self.target.exists())

    def test_publication(self):
        self.fixture([0, 120])
        self.assertIn('schedule mismatch', self.restore(1, extra=['--stock-every', '1']).stderr)
        self.assertIn('origin mismatch', self.restore(1, extra=['--origin-utc', '1001']).stderr)
        self.assertFalse(self.target.exists())
        self.restore(72, 'log')
        self.assertFalse(self.target.exists())
        self.restore(71, 'start')
        self.assertEqual(len(list(self.target.glob('*.sqlite'))), 4)
        self.assertEqual((self.target/'samples.jsonl').read_bytes(), b'')
        self.assertEqual(json.loads((self.target/'environment.json').read_text())['origin_utc'], 1000)
        result = json.loads(self.cli('host_soak.py', [self.target, *self.args, '--restart']).stdout)
        self.assertEqual((result['executed'], result['timed_samples'], result['missed']), (0, 0, 1))

    def lagging(self, control):
        self.fixture([0], control)
        result = json.loads(self.restore().stdout)
        self.assertEqual(result['excluded_before_slot'], 4)
        stock = result['markets']['stock']
        self.assertEqual((stock['scheduled'], stock['missed'], stock['paused'], stock.get('stopped', 0)), (1, 1, 0, 0))

    def test_lagging_pause(self):
        self.lagging('pause')

    def test_lagging_stop(self):
        self.lagging('stop')
