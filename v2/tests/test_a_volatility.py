import unittest

from fl2 import volatility as vol


class Baselines(unittest.TestCase):
    def test_fixed(self):
        self.assertEqual(vol.fixed_variance([0, 2]), 1)

    def test_trailing(self):
        self.assertEqual(vol.mean_square_20([99] + [0] * 19 + [-2]), .2)
        with self.assertRaises(ValueError):
            vol.mean_square_20([1] * 19)
