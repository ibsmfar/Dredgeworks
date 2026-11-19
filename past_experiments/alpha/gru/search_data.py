"""Audited train/validation-only numeric cache for independent CPU search workers."""
import json
from pathlib import Path

import torch

from .class_weight_trial import sha
from .local_cohort import sources
from .quiet import Coin, FEATURES, SCHEMA, prepare
from .run_quiet import write
from .run_trial import daily_rate
from .scaling_trial import apply_scaler, fit_scaler

CACHE_SCHEMA = 'alpha-search-inputs-v1'
SPLITS = ('train', 'validation')


def atomic_save(value, path):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + '.tmp')
    torch.save(value, tmp)
    tmp.replace(path)


def validate_splits(splits):
    if set(splits) != set(SPLITS) or any(not splits[s] for s in SPLITS):
        raise ValueError('Search requires only nonempty train and validation splits')
    coins = [c for s in SPLITS for c in splits[s]]
    if len({c.mint for c in coins}) != len(coins):
        raise ValueError('Duplicate mint across search inputs')
    if max(c.end for c in splits['train']) > min(c.start for c in splits['validation']):
        raise ValueError('Training coverage overlaps validation')
    for c in coins:
        if c.x.shape != (len(c.y), len(FEATURES)) or not torch.isfinite(c.x).all():
            raise ValueError('Invalid input tensor')
        if not torch.isclose(c.w.sum(), torch.tensor(1.), atol=1e-5):
            raise ValueError('Coin must have unit total training weight')
    # These are separate reporting populations, not grounds for dropping coins.
    for s in SPLITS:
        for k in (0, 1):
            if not any(((c.y != -100) & (c.kinds == k)).any() for c in splits[s]):
                raise ValueError(f'{s} has no eligible group {k} observations')


def save_cache(splits, path, provenance):
    validate_splits(splits)
    scaler = fit_scaler(splits['train'], split='train')
    packed = {}
    for s in SPLITS:
        packed[s] = []
        for c in splits[s]:
            # Avoid dataclasses.asdict deep-copying the large tensors.
            row = {name: getattr(c, name) for name in c.__dataclass_fields__}
            row['scaled_x'] = apply_scaler(c.x, scaler)
            packed[s].append(row)
    atomic_save(dict(schema=CACHE_SCHEMA, feature_schema=SCHEMA,
                     features=list(FEATURES), splits=packed, scaler=scaler,
                     provenance=provenance), path)


def load_cache(path):
    # MAP_PRIVATE file-backed tensors: the OS shares clean pages between workers.
    # Treat all views as immutable; no worker transforms or updates input tensors.
    saved = torch.load(path, mmap=True, map_location='cpu', weights_only=True)
    if (saved['schema'] != CACHE_SCHEMA or saved['feature_schema'] != SCHEMA
            or saved['features'] != list(FEATURES) or set(saved['splits']) != set(SPLITS)):
        raise ValueError('Search cache contract mismatch')
    variants = {}
    for scaled in (False, True):
        variants[scaled] = {}
        for s in SPLITS:
            variants[scaled][s] = [Coin(**{**{k: v for k, v in r.items() if k != 'scaled_x'},
                                           'x': r['scaled_x'] if scaled else r['x']})
                                  for r in saved['splits'][s]]
    return variants, saved['scaler'], saved['provenance']


def prepare_cache(local, reference, path, progress):
    local, reference, path = map(Path, (local, reference, path))
    old = json.loads((reference / 'manifest.json').read_text())
    inspections = json.loads((reference / 'inspection.json').read_text())
    cohort = json.loads((local / 'manifest.json').read_text())
    if sha(local / 'manifest.json') != old['source_manifest_sha256']:
        raise ValueError('Frozen cohort manifest changed')
    for name in ('quiet.py', 'features.py', 'model.py', 'contract.py', 'archive.py',
                 'local_cohort.py', 'run_trial.py'):
        if sha(Path(__file__).with_name(name)) != old['code_sha256'][name]:
            raise ValueError(f'Original data contract changed: {name}')
    splits, audits, fx_hashes = {}, {}, {}
    size = 0
    for split in SPLITS:  # Deliberately never request/decode test sources.
        day = cohort['splits'][split]['day']
        fx_path = local / f'fx_{day}.json'
        fx, _ = daily_rate(fx_path, day)
        fx_hashes[day] = sha(fx_path)
        coins = []
        for i, (source, row) in enumerate(sources(local, split), 1):
            progress(stage='preparing', split=split, coin=i)
            if sha(local / row['file']) != row['sha256']:
                raise ValueError(f'Raw source changed: {source.coin["mint"]}')
            c = prepare(source.transactions, source.coin['mint'], source.graduation,
                        source.coverage_end, fx, row['inspection'])
            expected = dict(inspections[c.mint])
            if expected.pop('split') != split or c.audit != expected:
                raise ValueError('Prepared input audit differs from existing experiment')
            size += sum(t.numel() * t.element_size() for t in (c.x, c.y, c.kinds, c.w))
            if size > 1024 ** 3:
                raise MemoryError('Unscaled numeric inputs exceed 1 GiB preparation budget')
            coins.append(c)
            audits[c.mint] = dict(split=split, **c.audit)
        splits[split] = coins
    if [len(splits[s]) for s in SPLITS] != [100, 50]:
        raise ValueError('Expected frozen 100 training / 50 validation cohort')
    provenance = dict(mode='emerald', source_manifest_sha256=sha(local / 'manifest.json'),
                      reference_inspection_sha256=sha(reference / 'inspection.json'),
                      fx_sha256=fx_hashes, unscaled_tensor_bytes=size)
    save_cache(splits, path, provenance)
    write(path.with_suffix('.inspection.json'), audits)
