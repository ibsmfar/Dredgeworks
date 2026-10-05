"""Synthetic-only infrastructure checks. No Emerald decoding or actual search."""
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures import Future
import json
import multiprocessing as mp
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import torch

from . import search
from .class_weight_trial import sha
from .quiet import Forecast, FEATURES, prepare
from .scaling_trial import apply_scaler
from .search_data import save_cache, load_cache, validate_splits
from .test_quiet import swap


def fixture():
    def coin(mint, start, prices):
        swaps = [swap(start+t, p) for t, p in zip((0, 80, 240, 400), prices)]
        return prepare(lambda: iter([[s] for s in swaps]), mint, start, start+900, 1.)
    return dict(train=[coin('a', 0, (1, 1.2, .7, 1.4)), coin('b', 0, (1, .8, 1.1, .6))],
                validation=[coin('c', 1000, (1, 1.4, .6, 1.2)), coin('d', 1000, (1, .6, .9, .8))])


class SearchTests(unittest.TestCase):
    def setUp(self):
        torch.set_num_threads(1)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cache = self.root / 'inputs.pt'
        save_cache(fixture(), self.cache, dict(mode='synthetic'))
        self.sha = sha(self.cache)
        search._DATA, search._SCALER, _ = load_cache(self.cache)
        search._CACHE_SHA = self.sha

    def test_grid_and_default_contract(self):
        self.assertEqual(len(search.grid()), 16)
        self.assertEqual(len({c.key for c in search.grid()}), 16)
        self.assertEqual(search.Settings(), search.Settings(40, 8, .001))
        p = search.protocol()
        self.assertEqual(p['splits'], ['train', 'validation'])
        self.assertFalse(p['test_loaded'])
        torch.manual_seed(7)
        original = Forecast('gru')
        torch.manual_seed(7)
        candidate = search.SearchGRU(search.Config(32, 1, .001, False))
        for k, v in original.state_dict().items():
            torch.testing.assert_close(v, candidate.state_dict()[k], rtol=0, atol=0)
        for config in search.grid():
            z, h = search.SearchGRU(config)(torch.zeros(1, 3, len(FEATURES)))
            self.assertEqual(z.shape, (3, 5))
            self.assertEqual(h.shape, (config.layers, 1, config.hidden))

    def test_cache_only_train_validation_and_scaler_train_only(self):
        d, scaler, _ = load_cache(self.cache)
        self.assertEqual(set(d[False]), {'train', 'validation'})
        self.assertEqual(scaler['training_mints'], ['a', 'b'])
        c = d[False]['validation'][0]
        torch.testing.assert_close(apply_scaler(c.x, scaler), d[True]['validation'][0].x)
        poisoned = fixture()
        poisoned['validation'][0].x.fill_(10000)
        other = self.root / 'other.pt'
        save_cache(poisoned, other, dict(mode='synthetic'))
        self.assertEqual(load_cache(other)[1], scaler)
        bad = fixture()
        bad['test'] = bad['validation']
        with self.assertRaises(ValueError):
            save_cache(bad, other, {})

    def test_split_overlap_and_duplicates_rejected(self):
        bad = fixture()
        bad['validation'][0].mint = 'a'
        with self.assertRaises(ValueError):
            validate_splits(bad)
        bad = fixture()
        bad['validation'][0].start = 800
        with self.assertRaises(ValueError):
            validate_splits(bad)

    def test_epoch_resume_matches_uninterrupted_and_inputs_unchanged(self):
        config = search.Config(8, 2, .001, True)
        settings = search.Settings(3, 8, .001)
        before = {s: [c.x.clone() for c in cs] for s, cs in search._DATA[True].items()}
        full = search.fit_trial(config, 7, settings, self.root / 'full')
        partial = search.fit_trial(config, 7, settings, self.root / 'resume', epoch_limit=1)
        self.assertEqual(partial['status'], 'interrupted')
        resumed = search.fit_trial(config, 7, settings, self.root / 'resume')
        self.assertEqual(full['score'], resumed['score'])
        self.assertEqual(full['validation'], resumed['validation'])
        self.assertEqual(full['classification'], resumed['classification'])
        for name in ('full', 'resume'):
            self.assertTrue((self.root / name / 'best.pt').exists())
        a = torch.load(self.root / 'full/latest.pt', weights_only=True)
        b = torch.load(self.root / 'resume/latest.pt', weights_only=True)
        for k, v in a['weights'].items():
            torch.testing.assert_close(v, b['weights'][k], rtol=0, atol=0)
        for idx, state in a['optimizer']['state'].items():
            for k, v in state.items():
                torch.testing.assert_close(v, b['optimizer']['state'][idx][k], rtol=0, atol=0)
        self.assertEqual(a['shuffle_rng'], b['shuffle_rng'])
        self.assertTrue(torch.equal(a['torch_rng'], b['torch_rng']))
        for s, cs in search._DATA[True].items():
            for i, c in enumerate(cs):
                torch.testing.assert_close(before[s][i], c.x, rtol=0, atol=0)
        self.assertEqual(sha(self.cache), self.sha)

    def test_completed_trial_not_retrained_and_identity_guarded(self):
        c = search.Config(8, 1, .001, False)
        settings = search.Settings(1)
        folder = self.root / 'trial'
        result = search.fit_trial(c, 7, settings, folder)
        stamp = (folder / 'latest.pt').stat().st_mtime_ns
        with patch.object(search, 'train_coin', side_effect=AssertionError('retrained')):
            self.assertEqual(search.fit_trial(c, 7, settings, folder), result)
        self.assertEqual((folder / 'latest.pt').stat().st_mtime_ns, stamp)
        with self.assertRaises(ValueError):
            search.fit_trial(c, 17, settings, folder)
        with (folder / 'best.pt').open('ab') as f:
            f.write(b'changed')
        with self.assertRaises(ValueError):
            search.fit_trial(c, 7, settings, folder)

    def test_patience_uses_macro_f1_not_ce(self):
        c = search.Config(8, 1, .001, False)
        real = search.classification
        scores = iter((.30, .3005, .3006))
        def fake(report):
            r = real(report)
            r['active']['macro_f1'] = next(scores)
            return r
        with patch.object(search, 'classification', side_effect=fake):
            r = search.fit_trial(c, 7, search.Settings(20, 2, .001), self.root / 'patience')
        self.assertEqual(r['epochs'], 3)
        self.assertEqual(r['best_epoch'], 3)  # Tiny gains saved, but don't reset patience.
        self.assertEqual(r['stop_reason'], 'patience')
        self.assertEqual(r['score'], .3006)

    def test_lock_and_dynamic_admission(self):
        with search.run_lock(self.root):
            with self.assertRaises(RuntimeError):
                with search.run_lock(self.root):
                    pass
        (self.root / 'control.json').write_text('{"max_workers": 2}')
        self.assertEqual(search.admission_limit(self.root, 8), 2)
        (self.root / 'control.json').write_text('{"max_workers": 9}')
        with self.assertRaises(ValueError):
            search.admission_limit(self.root, 8)

    def test_drained_queue_and_failure_do_not_admit_more_jobs(self):
        class FailPool:
            def __init__(self): self.calls = 0
            def submit(self, *args):
                self.calls += 1
                f = Future()
                f.set_exception(ValueError('synthetic failure'))
                return f
        pool = FailPool()
        jobs = [(search.grid()[0], 7), (search.grid()[1], 7)]
        (self.root / 'control.json').write_text('{"max_workers": 0}')
        with patch.object(search, 'system_pressure', return_value=1):
            self.assertIsNone(search.run_stage(pool, jobs, search.Settings(), self.root, 8, 'drain'))
        self.assertEqual(pool.calls, 0)
        (self.root / 'control.json').write_text('{"max_workers": 8}')
        with patch.object(search, 'system_pressure', return_value=2):
            with self.assertRaises(RuntimeError):
                search.run_stage(pool, jobs, search.Settings(), self.root, 8, 'failure')
        self.assertEqual(pool.calls, 1)  # Pressure allowed one; failure prevented the second.

    def test_spawn_two_workers_and_resume_queue(self):
        jobs = [(search.Config(8, 1, .001, False), 7), (search.Config(8, 2, .001, True), 7)]
        settings = search.Settings(2)
        with patch.object(search, 'system_pressure', return_value=1), ProcessPoolExecutor(max_workers=2, mp_context=mp.get_context('spawn'),
                                 initializer=search.initialize_worker,
                                 initargs=(str(self.cache), self.sha)) as pool:
            results = search.run_stage(pool, jobs, settings, self.root, 2, 'smoke')
            repeated = search.run_stage(pool, jobs, settings, self.root, 2, 'smoke_resume')
        self.assertEqual(len(results), 2)
        self.assertEqual(len({r['pid'] for r in results}), 2)
        self.assertEqual(sorted(results, key=search.ranking_key), sorted(repeated, key=search.ranking_key))
        self.assertEqual(sha(self.cache), self.sha)
        for c, seed in jobs:
            sequential = search.fit_trial(c, seed, settings, self.root / ('serial_' + c.key))
            parallel = next(r for r in results if r['id'] == search.trial_id(c, seed))
            self.assertEqual(sequential['validation'], parallel['validation'])
            self.assertEqual(sequential['upside_probabilities'], parallel['upside_probabilities'])

    def test_complete_eight_worker_synthetic_search(self):
        settings = search.Settings(1)
        with patch.object(search, 'system_pressure', return_value=1), ProcessPoolExecutor(
                max_workers=8, mp_context=mp.get_context('spawn'), initializer=search.initialize_worker,
                initargs=(str(self.cache), self.sha)) as pool:
            initial = search.run_stage(pool, [(c, 7) for c in search.grid()], settings,
                                       self.root, 8, 'synthetic_initial')
            finalists = [search.Config(**r['identity']['config']) for r in sorted(initial, key=search.ranking_key)[:2]]
            extra = search.run_stage(pool, [(c, s) for c in finalists for s in (17, 29)],
                                     settings, self.root, 8, 'synthetic_confirmation')
        r = search.final_report(initial, extra, finalists)
        self.assertEqual(len(initial)+len(extra), 20)
        self.assertEqual(len(r['ranking']), 2)
        self.assertEqual(len({trial['pid'] for trial in initial}), 8)
        self.assertEqual(sha(self.cache), self.sha)

    def test_finalists_and_three_seed_ranking(self):
        configs = search.grid()[:2]
        def result(c, seed, score):
            return dict(identity=dict(config=search.asdict(c), seed=seed),
                        score=score, id=search.trial_id(c, seed),
                        validation=dict(coin_mean=dict(active=dict(cross_entropy=1.))))
        initial = [result(configs[0], 7, .5), result(configs[1], 7, .4)]
        extra = [result(configs[0], s, .1) for s in (17, 29)]
        extra += [result(configs[1], s, .4) for s in (17, 29)]
        r = search.final_report(initial, extra, configs)
        self.assertEqual(r['selected_configuration'], search.asdict(configs[1]))
        self.assertAlmostEqual(r['ranking'][0]['std_macro_f1'], 0.)
        with self.assertRaises(ValueError):
            search.final_report(initial, extra[:-1], configs)

    def test_plan_only_does_not_create_output(self):
        out = self.root / 'not_created'
        run = subprocess.run([sys.executable, '-m', 'alpha.gru.search', '--output', str(out)],
                             capture_output=True, text=True, check=True)
        p = json.loads(run.stdout)
        self.assertEqual(p['status'], 'plan_only')
        self.assertEqual(p['initial_fits'] + p['confirmation_fits'], 20)
        self.assertFalse(out.exists())


if __name__ == '__main__':
    unittest.main()
