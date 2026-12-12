import unittest

from fl2.market import Close, History


class KnowledgeTime(unittest.TestCase):
    def test_late_split_revision(self):
        first = Close(1, 1, 0, 100)
        old = Close(2, 3, 0, 49, 2)
        correction = Close(2, 4, 1, 50, 2)
        h = History([1, 2], [first, correction, old, old])
        with self.assertRaisesRegex(ValueError, 'not yet'):
            h.window(2, 1)
        self.assertLess(h.window(3, 1)[0], 0)
        self.assertEqual(h.window(4, 1), [0])
        with self.assertRaisesRegex(ValueError, 'conflicting'):
            History([2], [old, Close(2, 3, 0, 51)])

    def test_gap_is_not_a_return(self):
        for bad in ([], [Close(2, 2, 0, 0)], [Close(2, 2, 0, float('nan'))]):
            h = History([1, 2, 3, 4], [Close(t, t, 0, 10) for t in (1, 3, 4)] + bad)
            with self.assertRaises(ValueError):
                h.window(3, 1)
            self.assertEqual(h.window(4, 1), [0])
