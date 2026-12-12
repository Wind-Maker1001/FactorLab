import json
import subprocess
import sys
import unittest

from fl2.operations import invoke


class Calls(unittest.TestCase):
    def test_machine_and_api_errors(self):
        request = {'op': 'execution.recover', 'version': 1, 'args': {'wrong': 1}}
        result = subprocess.run([sys.executable, '-I', '-m', 'fl2.operations', '-'],
                                input=json.dumps(request), capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout), invoke(request))
        self.assertIn('output', invoke(request)['detail'])
