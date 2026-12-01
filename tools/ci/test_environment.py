"""CI dependency selection and cache invalidation contracts."""
from pathlib import Path
import tempfile
import unittest

from tools.ci.environment import ROOT, describe, install_command, requirement_inputs


class EnvironmentTests(unittest.TestCase):
    def test_nested_requirement_and_constraint_changes_invalidate_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'requirements').mkdir()
            entry = root / 'requirements/ci-locking.txt'
            numeric = root / 'requirements/numeric.txt'
            pins = root / 'requirements/pins.txt'
            entry.write_text('-r numeric.txt\n-c pins.txt\n', encoding='utf-8')
            numeric.write_text('numpy>=2\n', encoding='utf-8')
            pins.write_text('numpy==2.3.4\n', encoding='utf-8')
            before = describe(root, 'locking', 'uv')['cache_key']
            pins.write_text('numpy==2.3.5\n', encoding='utf-8')
            self.assertNotEqual(before, describe(root, 'locking', 'uv')['cache_key'])
            before = describe(root, 'locking', 'uv')['cache_key']
            numeric.write_text('numpy>=2\npandas>=2\n', encoding='utf-8')
            self.assertNotEqual(before, describe(root, 'locking', 'uv')['cache_key'])

    def test_unrelated_profiles_do_not_invalidate_locking(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'requirements').mkdir()
            (root / 'requirements/ci-locking.txt').write_text('pytest==8.4.2\n', encoding='utf-8')
            before = describe(root, 'locking', 'pip')['cache_key']
            (root / 'requirements/ci-research.txt').write_text('xgboost==2.1.4\n', encoding='utf-8')
            self.assertEqual(before, describe(root, 'locking', 'pip')['cache_key'])

    def test_cache_separates_target_platform_interpreter_and_installer(self):
        keys = {describe(ROOT, 'locking', installer, version, system, architecture)['cache_key']
                for installer in ('pip', 'uv') for version in ('3.13', '3.14')
                for system in ('Windows', 'Linux') for architecture in ('AMD64', 'aarch64')}
        self.assertEqual(len(keys), 16)

    def test_small_profiles_do_not_pull_research_or_supplier_inputs(self):
        for profile in ('locking', 'package', 'runtime-binance', 'runtime-alpaca',
                        'runtime-cloud', 'runtime-dr'):
            with self.subTest(profile=profile):
                inputs = requirement_inputs(ROOT, [f'requirements/ci-{profile}.txt'])
                self.assertNotIn('requirements/ci-research.txt', inputs)
                self.assertNotIn('requirements/suppliers.txt', inputs)

    def test_parallel_tools_are_opt_in(self):
        serial = install_command(ROOT, 'current', 'target-python')
        parallel = install_command(ROOT, 'current-parallel', 'target-python')
        self.assertEqual(parallel[:-2], serial)
        self.assertEqual(parallel[-2:], ['-r', str(ROOT / 'requirements/ci-parallel-test.txt')])
        self.assertNotIn('requirements/ci-parallel-test.txt',
                         requirement_inputs(ROOT, ['requirements/ci-current.txt']))

    def test_targeted_is_conservative_current_environment(self):
        self.assertEqual(install_command(ROOT, 'targeted', 'target-python', 'uv', 'uv-bin'),
                         install_command(ROOT, 'current', 'target-python', 'uv', 'uv-bin'))
        command = install_command(ROOT, 'locking', 'target-python', 'uv', 'uv-bin')
        self.assertEqual(command[:5], ['uv-bin', 'pip', 'install', '--python', 'target-python'])
        self.assertEqual(command[5:], ['-r', str(ROOT / 'requirements/ci-locking.txt')])


if __name__ == '__main__':
    unittest.main()
