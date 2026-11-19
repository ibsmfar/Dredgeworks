"""Explicitly gated, resumable CPU hyperparameter search. Never loads test coins."""
import os

# Set before torch/numpy import, including in fresh macOS spawn workers.
for _key in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS',
             'VECLIB_MAXIMUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_key] = '1'

import argparse
import copy
from concurrent.futures import ProcessPoolExecutor, wait, FIRST_COMPLETED
from contextlib import contextmanager, redirect_stdout, redirect_stderr
from dataclasses import asdict, dataclass
import fcntl
import hashlib
import itertools
import json
import math
import multiprocessing as mp
from pathlib import Path
import random
import statistics
import subprocess
import sys
import time
import traceback

import torch
from torch import nn

from .class_weight_trial import classification, probabilities, sha
from .quiet import FEATURES, SCHEMA, activity_prior, evaluate, train_coin
from .run_quiet import write
from .search_data import atomic_save, load_cache, prepare_cache

SEARCH_SCHEMA = 'alpha-parallel-search-v1'
ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUT = ROOT / 'alpha/generated/search_20260930_v1'
_DATA = _SCALER = _CACHE_SHA = None


@dataclass(frozen=True)
class Config:
    hidden: int
    layers: int
    lr: float
    standardized: bool

    @property
    def key(self):
        return f'h{self.hidden}_l{self.layers}_lr{self.lr:g}_std{int(self.standardized)}'


@dataclass(frozen=True)
class Settings:
    max_epochs: int = 40
    patience: int = 8
    min_delta: float = .001


def grid():
    return [Config(*v) for v in itertools.product((32, 64), (1, 2), (.0003, .001), (False, True))]


class SearchGRU(nn.Module):
    def __init__(self, config):
        super().__init__()
        self.body = nn.GRU(len(FEATURES), config.hidden, num_layers=config.layers,
                           batch_first=True, dropout=0.)
        self.head = nn.Linear(config.hidden, 5)

    def forward(self, x, hidden=None):
        z, hidden = self.body(x, hidden)
        return self.head(z)[0], hidden


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def protocol():
    names = ('search.py', 'search_data.py', 'quiet.py', 'scaling_trial.py', 'class_weight_trial.py',
             'probability_audit.py', 'run_quiet.py', 'features.py', 'model.py', 'contract.py',
             'archive.py', 'local_cohort.py', 'run_trial.py')
    return dict(schema=SEARCH_SCHEMA, features=list(FEATURES), feature_schema=SCHEMA,
                configs=[asdict(c) for c in grid()], settings=asdict(Settings()),
                initial_seed=7, finalist_seeds=[17, 29], finalists=2,
                selection='active validation macro-F1 from equal-coin confusion; five classes included',
                tie_break='lower active validation cross-entropy, then config key',
                objective='ordinary CE; equal coin mass; 80/20 active/quiet within coin',
                splits=['train', 'validation'], test_loaded=False,
                device='cpu', threads_per_worker=1, maximum_workers=8,
                torch_version=str(torch.__version__),
                code_sha256={name: sha(Path(__file__).with_name(name)) for name in names})


def initialize_worker(cache_path, expected_sha):
    global _DATA, _SCALER, _CACHE_SHA
    cache_path = Path(cache_path)
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.use_deterministic_algorithms(True)
    if sha(cache_path) != expected_sha:
        raise ValueError('Input cache changed')
    _DATA, _SCALER, _ = load_cache(cache_path)
    _CACHE_SHA = expected_sha


def load_model(path):
    saved = torch.load(path, map_location='cpu', weights_only=True)
    if saved['schema'] != SEARCH_SCHEMA or saved['features'] != list(FEATURES):
        raise ValueError('Search checkpoint contract mismatch')
    config = Config(**saved['config'])
    model = SearchGRU(config)
    model.load_state_dict(saved['weights'])
    model.eval()
    return model, saved['standardizer']


def trial_id(config, seed):
    return f'{config.key}_s{seed}'


def fit_trial(config, seed, settings, out, *, epoch_limit=None):
    """Worker-only fit; epoch_limit is a synthetic interruption test hook."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    identity = dict(config=asdict(config), seed=seed, settings=asdict(settings), cache_sha256=_CACHE_SHA)
    if (out / 'result.json').exists():
        result = json.loads((out / 'result.json').read_text())
        if result['identity'] != identity or sha(out / 'best.pt') != result['checkpoint_sha256']:
            raise ValueError('Completed trial identity/checkpoint changed')
        return result
    data = _DATA[config.standardized]
    torch.manual_seed(seed)
    model = SearchGRU(config)
    optimizer = torch.optim.Adam(model.parameters(), lr=config.lr)
    rng = random.Random(seed)
    history, epoch, bad, best_epoch = [], 0, 0, 0
    best = significant = -1.
    best_weights = None
    if (out / 'latest.pt').exists():
        saved = torch.load(out / 'latest.pt', map_location='cpu', weights_only=True)
        if saved['identity'] != identity:
            raise ValueError('Cannot resume with different configuration, settings or inputs')
        model.load_state_dict(saved['weights'])
        optimizer.load_state_dict(saved['optimizer'])
        rng.setstate(saved['shuffle_rng'])
        torch.set_rng_state(saved['torch_rng'])
        history, epoch, bad = saved['history'], saved['epoch'], saved['bad']
        best, significant = saved['best'], saved['significant']
        best_epoch, best_weights = saved['best_epoch'], saved['best_weights']
    while epoch < settings.max_epochs and bad < settings.patience:
        if epoch_limit is not None and epoch >= epoch_limit:
            return dict(status='interrupted', epoch=epoch)
        epoch += 1
        started = time.monotonic()
        ordered = list(data['train'])
        rng.shuffle(ordered)
        for i, coin in enumerate(ordered, 1):
            write(out / 'status.json', dict(status='running', stage='training', pid=os.getpid(),
                                           epoch=epoch, coin=i, coins=len(ordered)))
            train_coin(model, optimizer, coin)
        write(out / 'status.json', dict(status='running', stage='validation', pid=os.getpid(), epoch=epoch))
        val = evaluate(model, data['validation'])
        metrics = classification(val)
        score = metrics['active']['macro_f1']
        if not math.isfinite(score):
            raise ValueError('Nonfinite validation selection score')
        if score > best:
            best, best_epoch = score, epoch
            best_weights = copy.deepcopy(model.state_dict())
        if score > significant + settings.min_delta:
            significant, bad = score, 0
        else:
            bad += 1
        history.append(dict(epoch=epoch, seconds=time.monotonic()-started, validation=val,
                            classification=metrics, selection_score=score))
        # One authoritative atomic record; an interrupted epoch is replayed, never half-resumed.
        atomic_save(dict(identity=identity, weights=model.state_dict(), optimizer=optimizer.state_dict(),
                         shuffle_rng=rng.getstate(), torch_rng=torch.get_rng_state(), history=history,
                         epoch=epoch, bad=bad, best=best, significant=significant,
                         best_epoch=best_epoch, best_weights=best_weights), out / 'latest.pt')
        write(out / 'history.json', history)
        print(f'epoch {epoch}: active macro-F1 {score:.6f}; best {best_epoch}; patience {bad}/{settings.patience}', flush=True)
    if best_weights is None:
        raise ValueError('No completed epoch')
    model.load_state_dict(best_weights)
    # best.pt is an inference checkpoint, latest.pt is the complete resumption state.
    checkpoint = dict(schema=SEARCH_SCHEMA, features=list(FEATURES), config=asdict(config),
                      weights=best_weights, epoch=best_epoch, identity=identity,
                      standardizer=_SCALER if config.standardized else None)
    atomic_save(checkpoint, out / 'best.pt')
    reloaded, scaler = load_model(out / 'best.pt')
    for k, v in model.state_dict().items():
        torch.testing.assert_close(v, reloaded.state_dict()[k], rtol=0, atol=0)
    result = dict(status='complete', identity=identity, id=trial_id(config, seed),
                  epochs=epoch, best_epoch=best_epoch, score=best, pid=os.getpid(),
                  stop_reason='patience' if bad >= settings.patience else 'max_epochs',
                  parameters=sum(p.numel() for p in model.parameters()),
                  training_validation_seconds=sum(r['seconds'] for r in history),
                  validation=history[best_epoch-1]['validation'],
                  classification=history[best_epoch-1]['classification'],
                  upside_probabilities=probabilities(reloaded, data['validation']),
                  checkpoint_sha256=sha(out / 'best.pt'))
    write(out / 'history.json', history)
    write(out / 'result.json', result)
    write(out / 'status.json', dict(status='complete', epoch=epoch, best_epoch=best_epoch, pid=os.getpid()))
    return result


def worker_job(config, seed, settings, folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    # Also protects against orphaned workers if a supervisor was killed before resume.
    with run_lock(folder), (folder / 'worker.log').open('a', buffering=1) as log, redirect_stdout(log), redirect_stderr(log):
        try:
            return fit_trial(config, seed, settings, folder)
        except BaseException as exc:
            traceback.print_exc()
            write(folder / 'status.json', dict(status='failed', error=str(exc), pid=os.getpid()))
            raise


def ranking_key(result):
    return (-result['score'], result['validation']['coin_mean']['active']['cross_entropy'],
            result['id'])


def admission_limit(out, workers):
    control = Path(out) / 'control.json'
    cap = json.loads(control.read_text()).get('max_workers', workers) if control.exists() else workers
    if type(cap) is not int or not 0 <= cap <= workers:
        raise ValueError(f'control.max_workers must be an integer from 0 to {workers}')
    return cap


def system_pressure():
    """macOS read-only pressure signal; unknown platforms retain the explicit cap."""
    if sys.platform != 'darwin':
        return None
    try:
        r = subprocess.run(['/usr/sbin/sysctl', '-n', 'kern.memorystatus_vm_pressure_level'],
                           capture_output=True, text=True, timeout=1, check=True)
        return int(r.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def run_stage(pool, jobs, settings, out, workers, stage):
    """Keep at most the admission cap running; save queue/results as jobs finish."""
    out = Path(out)
    pending = list(jobs)
    running, results, failures = {}, [], []
    stage_start = time.monotonic()
    while pending or running:
        cap = admission_limit(out, workers)
        pressure = system_pressure()
        if pressure is not None and pressure > 1:
            cap = min(cap, 1)  # Drain toward one worker; do not kill in-flight fits.
        while pending and len(running) < cap:
            config, seed = pending.pop(0)
            name = trial_id(config, seed)
            task = pool.submit(worker_job, config, seed, settings, out / 'trials' / name)
            running[task] = name
        write(out / 'status.json', dict(status='running', stage=stage, pid=os.getpid(),
              workers=workers, admission_cap=cap, running=list(running.values()),
              memory_pressure_level=pressure,
              pending=[trial_id(c, s) for c, s in pending], completed=[r['id'] for r in results],
              failures=failures, stage_seconds=time.monotonic()-stage_start))
        if not running:
            if pending:
                write(out / 'status.json', dict(status='paused', stage=stage, reason='admission cap zero'))
                return None
            break
        done, _ = wait(running, timeout=5, return_when=FIRST_COMPLETED)
        for task in done:
            name = running.pop(task)
            try:
                result = task.result()
                results.append(result)
                print(f'{stage}: {len(results)}/{len(jobs)} finished; {name}: macro-F1 {result["score"]:.4f}', flush=True)
            except Exception as exc:
                failures.append(dict(id=name, error=f'{type(exc).__name__}: {exc}'))
                # Stop admitting jobs after failure; allow already running trials to finish.
                pending.clear()
        write(out / f'{stage}_leaderboard.json', sorted(results, key=ranking_key))
    if failures:
        write(out / 'status.json', dict(status='failed', stage=stage, failures=failures))
        raise RuntimeError('Search stage failed; completed trials preserved. Inspect worker.log before resume.')
    return results


@contextmanager
def run_lock(folder):
    with (Path(folder) / '.lock').open('a') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('Another search supervisor holds this output directory') from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def final_report(initial, extra, finalists):
    combined = initial + extra
    rows = []
    for config in finalists:
        trials = [r for r in combined if r['identity']['config'] == asdict(config)]
        if sorted(r['identity']['seed'] for r in trials) != [7, 17, 29]:
            raise ValueError('Finalist requires exactly three seeds')
        scores = [r['score'] for r in trials]
        rows.append(dict(config=asdict(config), mean_macro_f1=statistics.mean(scores),
                         std_macro_f1=statistics.stdev(scores), min_macro_f1=min(scores),
                         mean_active_ce=statistics.mean(r['validation']['coin_mean']['active']['cross_entropy'] for r in trials),
                         seeds=[dict(seed=r['identity']['seed'], score=r['score'], id=r['id']) for r in trials]))
    rows.sort(key=lambda r: (-r['mean_macro_f1'], r['mean_active_ce'], Config(**r['config']).key))
    return dict(status='complete', ranking=rows, selected_configuration=rows[0]['config'],
                selection='mean active validation macro-F1 over seeds 7,17,29',
                caveat='Exploratory reused validation cohort; seeds are not CV folds or independent dates. No test evaluation or promotion.')


def execute(out, workers, resume):
    out = Path(out).resolve()
    if not 1 <= workers <= 8:
        raise ValueError('Workers must be between 1 and 8')
    if resume:
        if not out.is_dir():
            raise ValueError('No search directory to resume')
    else:
        out.mkdir(parents=True, exist_ok=False)
    with run_lock(out):
        p = protocol()
        if resume:
            if json.loads((out / 'protocol.json').read_text()) != p:
                raise ValueError('Search protocol/code/runtime changed; use a new output directory')
        else:
            write(out / 'protocol.json', p)
            write(out / 'control.json', dict(max_workers=workers))
        torch.set_num_threads(1)
        cache = out / 'inputs.pt'
        meta = out / 'inputs.json'
        if not meta.exists():
            prepare_cache(ROOT / 'alpha/generated/emerald_cohort_200_local',
                          ROOT / 'alpha/generated/quiet_20260929_v1', cache,
                          lambda **kw: write(out / 'status.json', dict(status='running', **kw)))
            write(meta, dict(sha256=sha(cache), protocol_sha256=fingerprint(p)))
        metadata = json.loads(meta.read_text())
        if metadata != dict(sha256=sha(cache), protocol_sha256=fingerprint(p)):
            raise ValueError('Search cache identity mismatch')
        variants, scaler, provenance = load_cache(cache)
        if provenance['mode'] != 'emerald':
            raise ValueError('Real search refuses synthetic inputs')
        # Training-only constant baseline, scored on validation, no fitting to validation labels.
        if not (out / 'baseline.json').exists():
            d = variants[False]
            r = evaluate(None, d['validation'], activity_prior(d['train']))
            write(out / 'baseline.json', dict(validation=r, classification=classification(r)))
            write(out / 'standardizer.json', scaler)
        del variants
        with ProcessPoolExecutor(max_workers=workers, mp_context=mp.get_context('spawn'),
                                 initializer=initialize_worker, initargs=(str(cache), metadata['sha256'])) as pool:
            initial = run_stage(pool, [(c, 7) for c in grid()], Settings(), out, workers, 'initial')
            if initial is None:
                return
            ranked = sorted(initial, key=ranking_key)
            finalists = [Config(**r['identity']['config']) for r in ranked[:2]]
            selection = dict(configs=[asdict(c) for c in finalists],
                             initial_checkpoint_sha256={r['id']: r['checkpoint_sha256'] for r in ranked})
            path = out / 'finalists.json'
            if path.exists() and json.loads(path.read_text()) != selection:
                raise ValueError('Frozen finalist selection changed')
            write(path, selection)
            extra = run_stage(pool, [(c, s) for c in finalists for s in (17, 29)],
                              Settings(), out, workers, 'confirmation')
            if extra is None:
                return
        if sha(cache) != metadata['sha256']:
            raise ValueError('Input cache changed during search')
        report = final_report(initial, extra, finalists)
        write(out / 'summary.json', report)
        lines = ['# Alpha exploratory search', '', report['caveat'], '',
                 '| Configuration | Mean active macro-F1 | Seed SD | Mean active CE |',
                 '|---|---:|---:|---:|']
        for row in report['ranking']:
            lines.append(f'| {Config(**row["config"]).key} | {row["mean_macro_f1"]:.4f} | {row["std_macro_f1"]:.4f} | {row["mean_active_ce"]:.4f} |')
        # Generated report; no source file editing at runtime.
        (out / 'SUMMARY.md').write_text('\n'.join(lines) + '\n')
        write(out / 'status.json', dict(status='complete', trials=len(initial)+len(extra), test_loaded=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--workers', type=int, default=8, choices=range(1, 9))
    parser.add_argument('--output', type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    if not args.execute:
        print(json.dumps(dict(status='plan_only', initial_fits=16, confirmation_fits=4,
                              workers=args.workers, output=str(args.output), protocol=protocol()), indent=2))
        return
    execute(args.output, args.workers, args.resume)


if __name__ == '__main__':
    main()
