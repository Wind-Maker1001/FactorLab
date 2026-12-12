import unittest

from fl2 import volatility as vol


class Daily(unittest.TestCase):
    def test_frozen(self):
        state = vol.FrozenVariance(60, 1., 2., .02, .08, .90)
        self.assertAlmostEqual(state.forecast(), 1.24)
        with self.assertRaises(ValueError):
            state.advance(60, 2.)
        self.assertAlmostEqual(state.advance(120, -1.).forecast(), 1.216)
        self.assertAlmostEqual(vol.ewma([1., 2.]), 1.18)


class Baselines(unittest.TestCase):
    def test_fixed(self):
        self.assertEqual(vol.fixed_variance([0, 2]), 1)

    def test_trailing(self):
        self.assertEqual(vol.mean_square_20([99] + [0] * 19 + [-2]), .2)
        with self.assertRaises(ValueError):
            vol.mean_square_20([1] * 19)
