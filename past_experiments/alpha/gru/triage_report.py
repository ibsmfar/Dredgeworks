"""Summarize completed triage artifacts without loading models or data."""
import json
from pathlib import Path
import torch
from .triage import OUT,ROOT,SEARCH
from .class_weight_trial import sha
from .run_quiet import write

def main():
    status=json.loads((OUT/'status.json').read_text())
    if status['status']!='complete': raise ValueError('Treatments incomplete')
    protocol=json.loads((OUT/'protocol.json').read_text())
    if sha(SEARCH/'inputs.pt')!=protocol['cache_sha256']: raise ValueError('Original cache changed')
    control_path=SEARCH/'trials/h32_l1_lr0.001_std0_s7/best.pt'
    if sha(control_path)!=protocol['control_checkpoint_sha256']: raise ValueError('Original control changed')
    refs=json.loads((OUT/'references.json').read_text()); treatments=json.loads((OUT/'treatments.json').read_text())
    update_counts={}
    for name,r in treatments.items():
        saved=torch.load(OUT/name/'latest.pt',map_location='cpu',weights_only=True)
        steps={int(v['step']) for v in saved['optimizer']['state'].values()}
        if steps!={r['epochs']*100}: raise ValueError('Optimizer update count changed')
        update_counts[name]=r['epochs']*100
    models={'search32_control':refs['search32_control'],**treatments}
    lines=['# Alpha diagnostic results, October 1, 2026 (Chicago)','',
      'Completed the authorized local-only checks. No extra practice, more frequent',
      'updates, test-coin loading, acquisition, trading or legacy restart. All three',
      'treatments used the same 100 train / 50 validation coins, seed 7, ordinary',
      '80/20 equal-coin loss, Adam .001, clip 1, one update per coin, maximum 40 epochs',
      'and the existing active-validation macro-F1 selection/patience policy.', '',
      '## Controlled comparisons','',
      '| Model | Selected epoch | Train macro-F1 | Validation macro-F1 | Train CE | Validation CE | Train moderate/large gain recall |',
      '|---|---:|---:|---:|---:|---:|---:|']
    for name,r in models.items():
        t=r['train']['classification']['active']; v=r['validation']['classification']['active']
        tc=r['train']['metrics']['active']['cross_entropy']; vc=r['validation']['metrics']['active']['cross_entropy']
        epoch=r.get('best_epoch',34)
        lines.append(f'| {name} | {epoch} | {t["macro_f1"]:.4f} | {v["macro_f1"]:.4f} | {tc:.4f} | {vc:.4f} | {t["recall"][3]*100:.2f}% / {t["recall"][4]*100:.2f}% |')
    lines += ['', 'Control: the historical unscaled one-layer GRU32 search checkpoint. Longer memory',
      'merges original complete minute chunks into five-minute blocks, at most 10,240 rows.',
      'Capacity changes width to 128. Recent context adds causal 120-second log-volume,',
      'buy-volume share and log-price change, with train-only scaling of extra channels.',
      'Original eleven channels remain unchanged. Extra scaler and schema are saved with',
      'the new checkpoint; these diagnostic checkpoints are not compatible production replacements.', '',
      'Training scores are frozen whole-training-set replays after each epoch; selection uses',
      'validation only. Full per-class confusion matrices, recalls, CE/Brier and gradient norms',
      'are in each history.json. Fresh first-epoch control reproduced the old fitter exactly.',
      'The existing control is not refitted for 40 epochs. New best checkpoints reloaded',
      'successfully; old checkpoint/cache hashes remain unchanged.', '',
      '## Data/target audit','',
      'Independently reconstructed deadline bucket labels for all 150 cached train/validation',
      'histories using recorded log-prices. One float32 boundary ambiguity was resolved against',
      'raw prices: the saved label was correct. Independently calculated tracked inputs and',
      'labels from six deterministic training raw histories plus that validation history;',
      'all matched. Hash, order, coverage and mask checks passed. The raw adapter/decoder',
      'is shared with the original pipeline: this is not an independent Solana event parser',
      'or a raw audit of all 150 coins. No price quality/executability guarantee follows.', '']
    audits=json.loads((OUT/'transaction_end_path_audit.json').read_text())
    for split in ('train','validation'):
        share=audits[split]['equal_coin_peak_hit_endpoint_miss_share']
        lines.append(f'{split}: {share*100:.2f}% of active origins, with equal coin weighting, reached a recorded +20% within five minutes but ended below +20%.')
    lines += ['', 'This demonstrates information discarded by the endpoint target, not a predictive',
      'signal or a profitable strategy. Rolling examples overlap; peaks use observed',
      'scorable transaction-end execution marks without costs, latency, path risk or fill simulation.',
      'Internal-swap peaks are excluded. Zero-output final events are excluded; this does not',
      'reconstruct rare mixed transactions with a last internal zero-output sale. Targets were not changed.', '',
      '## Existing class-weighting treatment','',
      '| Model | Train macro-F1 | Validation macro-F1 | Train CE | Validation CE | Train moderate/large gain recall |',
      '|---|---:|---:|---:|---:|---:|']
    for name in ['ordinary32','class_weighted32']:
        r=refs[name]; t=r['train']['classification']['active']; v=r['validation']['classification']['active']
        lines.append(f'| {name} | {t["macro_f1"]:.4f} | {v["macro_f1"]:.4f} | {r["train"]["metrics"]["active"]["cross_entropy"]:.4f} | {r["validation"]["metrics"]["active"]["cross_entropy"]:.4f} | {t["recall"][3]*100:.2f}% / {t["recall"][4]*100:.2f}% |')
    lines += ['', 'This is frozen replay of existing weights. The historical class-weighting comparison',
      'used CE checkpoint selection, so compare its two models to each other, not as a',
      'matched substitute for the macro-F1-selected search control. This specific treatment',
      'did not resolve gain recognition; it does not rule out every balancing method.', '',
      '## Limits','',
      'These single-seed, reused-validation comparisons can implicate a setting, not',
      'establish a unique cause or a performance ceiling. Each treatment changes one',
      'defined aspect; it does not exhaust memory lengths, capacities or representations.',
      'Learning-rate, clipping and update frequency are held fixed. A larger model may',
      'need different optimization; a negative result cannot prove capacity sufficient.',
      'The user excluded the extra-practice/update-schedule investigation. No new target',
      'or follow-up experiment is automatically authorized. No model was promoted.', '',
      'Runner: alpha/gru/triage.py. Six synthetic tests passed for causal same-timestamp',
      'summaries, raw/reference label alignment, unchanged forward memory under recutting,',
      'one Adam step per coin, changed backward gradient under merging, and train-only',
      'extra-channel scaling and idempotent thread setup. The queued third treatment hit',
      'a worker-reuse startup bug: Torch interop threads were configured twice. Fixed only',
      'thread setup and launched recent120 in a fresh process; no data, model, optimizer',
      'or stopping settings changed. Earlier completed runs were preserved. The original',
      'runner snapshot and both code hashes are saved in the run folder.',
      'Artifacts: alpha/generated/triage_20261001_v1/.']
    path=ROOT/'alpha/gru/TRIAGE_RESULT_2026-10-01.md'; path.write_text('\n'.join(lines)+'\n')
    write(OUT/'preservation.json',dict(cache_unchanged=True,control_checkpoint_unchanged=True,test_loaded=False,optimizer_steps=update_counts,
                                    report=str(path),triage_code_sha256=sha(ROOT/'alpha/gru/triage.py')))
    print(path)

if __name__=='__main__': main()
