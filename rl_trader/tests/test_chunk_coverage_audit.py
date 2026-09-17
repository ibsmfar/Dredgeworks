import unittest
from rl_trader.chunk_coverage_audit import origin_coverage


class ChunkCoverageTests(unittest.TestCase):
    def test_short_episode_all_decisions_equally_covered(self):
        counts, origins = origin_coverage(16)
        self.assertEqual(origins, 1)
        self.assertTrue((counts==1).all())

    def test_long_episode_boundary_has_twentieth_of_interior_coverage(self):
        counts, origins = origin_coverage(100)
        self.assertEqual(origins, 81)
        self.assertEqual(counts[0], 1)
        self.assertEqual(counts[-1], 1)
        self.assertEqual(counts[30], 20)
        self.assertEqual(counts.sum(), origins*20)


if __name__ == '__main__':
    unittest.main()
