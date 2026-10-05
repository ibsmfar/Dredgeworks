"""Frozen train/validation replay of one existing search checkpoint; no fitting."""
import json
import time
from pathlib import Path

from .search import load_model, torch
from .search_data import load_cache
from .quiet import evaluate
from .class_weight_trial import classification, sha
from .run_quiet import write


def main():
    root = Path(__file__).resolve().parents[2]
    run = root / 'alpha/generated/search_20260930_v1'
    trial = run / 'trials/h64_l2_lr0.001_std1_s7'
    out = root / 'alpha/generated/train_replay_20260930_v1'
    out.mkdir(exist_ok=False)
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.use_deterministic_algorithms(True)
    started = time.monotonic()
    original = json.loads((trial / 'result.json').read_text())
    checkpoint_hash = sha(trial / 'best.pt')
    assert checkpoint_hash == original['checkpoint_sha256']
    assert sha(run / 'inputs.pt') == original['identity']['cache_sha256']
    model, scaler = load_model(trial / 'best.pt')
    for p in model.parameters():
        p.requires_grad_(False)
    before = {k: v.clone() for k, v in model.state_dict().items()}
    variants, cache_scaler, _ = load_cache(run / 'inputs.pt')
    assert scaler == cache_scaler
    data = variants[True]
    assert len(data['train']) == 100 and len(data['validation']) == 50
    assert set(c.mint for c in data['train']).isdisjoint(c.mint for c in data['validation'])
    report = dict(checkpoint=str(trial / 'best.pt'), checkpoint_sha256=checkpoint_hash,
                  best_epoch=original['best_epoch'], test_loaded=False, weights_updated=False)
    for split in ('train', 'validation'):
        print(f'Replaying {split}: {len(data[split])} coins', flush=True)
        metrics = evaluate(model, data[split])
        report[split] = dict(metrics=metrics, classification=classification(metrics))
        print(split, report[split]['classification']['active'], flush=True)
    assert report['validation']['classification'] == original['classification']
    assert report['validation']['metrics'] == original['validation']
    for k, v in model.state_dict().items():
        assert torch.equal(v, before[k])
    assert sha(trial / 'best.pt') == checkpoint_hash
    report['validation_reproduced_exactly'] = True
    report['seconds'] = time.monotonic() - started
    write(out / 'results.json', report)
    print('Saved', out / 'results.json', 'seconds', report['seconds'], flush=True)


if __name__ == '__main__':
    main()
