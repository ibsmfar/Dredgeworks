import random
import unittest
from types import SimpleNamespace
from rl_trader.entry_sampling_experiment import EntryTrainer
from rl_trader.trainer import Trainer


class EntrySamplingTests(unittest.TestCase):
    def test_default_preserves_uniform_rng_sequence(self):
        t=object.__new__(Trainer);t.rng=random.Random(7);ref=random.Random(7)
        self.assertEqual([t._choose_chunk_origin(99) for _ in range(100)],
                         [ref.randint(0,99) for _ in range(100)])

    def test_entry_mixture_has_coverage_and_short_episode_safety(self):
        t=object.__new__(EntryTrainer);t.rng=random.Random(7);t.config=SimpleNamespace(random_seed=7)
        origins=[t._choose_chunk_origin(99) for _ in range(10000)]
        self.assertTrue(.18 < origins.count(0)/len(origins) < .24)
        self.assertEqual(set(origins),set(range(100)))
        self.assertEqual(t._choose_chunk_origin(0),0)
