"""Train-only standardization experiment; unchanged ordinary-loss GRU."""
import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import time
import torch
from .quiet import FEATURES, SCHEMA, Forecast, prepare, evaluate
from .run_quiet import fit, write
from .class_weight_trial import sha, classification, probabilities
from .local_cohort import sources
from .run_trial import daily_rate

SCALED_SCHEMA = 'alpha-quiet-v1-standardized-eleven-features'
BINARY = (0, 9)


def fit_scaler(coins, *, split):
    if split != 'train' or not coins: raise ValueError('Fit only a nonempty training split')
    mean = torch.zeros(len(FEATURES), dtype=torch.float64)
    # Existing ordinary objective: equal coin mass, eligible rows, 80/20 groups.
    for c in coins:
        w = c.w.double() / c.w.double().sum()
        mean += (c.x.double() * w[:, None]).sum(0) / len(coins)
    variance = torch.zeros_like(mean)
    for c in coins:
        w = c.w.double() / c.w.double().sum()
        variance += ((c.x.double()-mean).square() * w[:, None]).sum(0) / len(coins)
    std = variance.sqrt(); scale = std.clamp_min(1e-6)
    mean[list(BINARY)] = 0.; scale[list(BINARY)] = 1.
    if not torch.isfinite(mean).all() or not torch.isfinite(scale).all(): raise ValueError('Nonfinite scaler')
    return dict(features=list(FEATURES), mean=mean.tolist(), scale=scale.tolist(),
                raw_std=std.tolist(), binary_indices=list(BINARY), fit_split='train',
                weighting='equal coins, existing eligible-row 80/20 active/quiet ordinary weights',
                low_variance_floor=1e-6, training_mints=[c.mint for c in coins])


def apply_scaler(x, scaler):
    if scaler['features'] != list(FEATURES) or x.shape[-1] != len(FEATURES): raise ValueError('Scaler feature mismatch')
    mean=torch.tensor(scaler['mean'], dtype=torch.float64)
    scale=torch.tensor(scaler['scale'], dtype=torch.float64)
    if (scale<=0).any() or not torch.isfinite(scale).all(): raise ValueError('Invalid scale')
    z=((x.double()-mean)/scale).float()
    if not torch.isfinite(z).all(): raise ValueError('Nonfinite standardized input')
    return z


def load_scaled(path):
    saved=torch.load(path,map_location='cpu',weights_only=True)
    if saved['schema']!=SCALED_SCHEMA or tuple(saved['features'])!=FEATURES:
        raise ValueError('Expected standardized checkpoint')
    scaler=saved['standardizer']
    apply_scaler(torch.zeros(1,len(FEATURES)),scaler)
    model=Forecast('gru'); model.load_state_dict(saved['weights']); model.eval()
    return model,scaler


def main():
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('--execute',action='store_true')
    if not parser.parse_args().execute: parser.error('--execute required')
    root=Path(__file__).resolve().parents[3]
    old=root/'alpha/generated/quiet_20260929_v1'; local=root/'alpha/generated/emerald_cohort_200_local'
    out=root/'alpha/generated/scaling_20260930_v1'; out.mkdir(exist_ok=False)
    status=dict(status='running',pid=os.getpid(),started=time.time())
    def progress(**kw):
        if kw.get('stage') in ('training','validation','frozen_evaluation','complete'): status.pop('split',None)
        status.update(kw); write(out/'status.json',status)
    try:
        torch.set_num_threads(1)
        original=json.loads((old/'manifest.json').read_text())
        inspections=json.loads((old/'inspection.json').read_text())
        cohort=json.loads((local/'manifest.json').read_text())
        for name in ('quiet.py','run_quiet.py','features.py','model.py','contract.py','archive.py','local_cohort.py','run_trial.py'):
            if sha(Path(__file__).with_name(name))!=original['code_sha256'][name]: raise ValueError(f'Baseline code changed: {name}')
        if sha(local/'manifest.json')!=original['source_manifest_sha256']: raise ValueError('Cohort changed')
        baseline_hash=sha(old/'gru/best.pt')
        protocol=dict(base_manifest=original,baseline_checkpoint_sha256=baseline_hash,code_sha256=sha(Path(__file__)),
            treatment='Training-only weighted mean/std after existing transforms; all continuous channels; binaries unchanged',
            weighting='Existing ordinary loss; equal coins, 80/20 active/quiet; scaler fit uses same eligible rows',
            selection='Unchanged validation cross-entropy, seed 7, Adam .001, patience 5, min_delta .001, max 100',
            interpretation='Exploratory reused cohort, no tuning or fresh-test claims',scaled_schema=SCALED_SCHEMA)
        write(out/'protocol.json',protocol)
        splits={}; audits={}; tensor_bytes=0
        for split in ('train','validation','test'):
            coins=[]; day=cohort['splits'][split]['day']; fx,_=daily_rate(local/f'fx_{day}.json',day)
            for i,(source,row) in enumerate(sources(local,split),1):
                progress(stage='preparing',split=split,coin=i)
                if sha(local/row['file'])!=row['sha256']: raise ValueError('Raw file changed')
                c=prepare(source.transactions,source.coin['mint'],source.graduation,source.coverage_end,fx,row['inspection'])
                expected=dict(inspections[c.mint]); expected.pop('split')
                if c.audit!=expected: raise ValueError('Prepared input audit changed')
                tensor_bytes+=sum(t.numel()*t.element_size() for t in (c.x,c.y,c.kinds,c.w))
                if tensor_bytes>1024**3: raise MemoryError('RAM budget exceeded')
                coins.append(c); audits[c.mint]=dict(split=split,**c.audit)
                print(f'Prepared {split} {i}',flush=True)
            splits[split]=coins
        all_coins=[c for cs in splits.values() for c in cs]
        if len({c.mint for c in all_coins})!=len(all_coins): raise ValueError('Duplicate coin')
        for a,b in (('train','validation'),('validation','test')):
            if max(c.end for c in splits[a])>min(c.start for c in splits[b]): raise ValueError('Coverage overlap')
        scaler=fit_scaler(splits['train'],split='train'); write(out/'standardizer.json',scaler)
        scaled={s:[replace(c,x=apply_scaler(c.x,scaler)) for c in cs] for s,cs in splits.items()}
        write(out/'inspection.json',audits)
        # Verify the fitted moments under exactly the declared weighting.
        check=fit_scaler(scaled['train'],split='train')
        continuous=[i for i in range(len(FEATURES)) if i not in BINARY and scaler['raw_std'][i]>=1e-6]
        for i in continuous:
            if abs(check['mean'][i])>1e-5 or abs(check['raw_std'][i]-1)>1e-5: raise ValueError('Scaler moment check failed')
        protocol.update(tensor_bytes_before_scaling=tensor_bytes,standardizer_sha256=sha(out/'standardizer.json'))
        write(out/'protocol.json',protocol)
        print('Scaler fitted and moments verified; beginning unchanged ordinary-loss fit.',flush=True)
        # Temporary fit checkpoints require the adjacent standardizer.json. Final files embed it.
        model=fit('gru',scaled,out/'standardized_gru',progress)
        for filename in ('best.pt','latest.pt'):
            path=out/'standardized_gru'/filename
            saved=torch.load(path,map_location='cpu',weights_only=True)
            saved.update(schema=SCALED_SCHEMA,base_schema=SCHEMA,standardizer=scaler)
            torch.save(saved,path)
        reloaded,loaded_scaler=load_scaled(out/'standardized_gru/best.pt')
        if loaded_scaler!=scaler: raise ValueError('Scaler checkpoint mismatch')
        for key,value in model.state_dict().items(): torch.testing.assert_close(value,reloaded.state_dict()[key],rtol=0,atol=0)
        progress(stage='frozen_evaluation')
        saved=torch.load(old/'gru/best.pt',map_location='cpu',weights_only=True)
        if saved['schema']!=SCHEMA or tuple(saved['features'])!=FEATURES: raise ValueError('Baseline checkpoint contract')
        baseline=Forecast('gru'); baseline.load_state_dict(saved['weights'])
        results={}; diagnostics={}; prob={}
        for split in ('validation','test'):
            results[split]={}; diagnostics[split]={}; prob[split]={}
            for name,m,cs in (('ordinary',baseline,splits[split]),('standardized',reloaded,scaled[split])):
                r=evaluate(m,cs); results[split][name]=r; diagnostics[split][name]=classification(r)
                prob[split][name]=probabilities(m,cs)
            write(out/'results.json',results); write(out/'classification.json',diagnostics); write(out/'probabilities.json',prob)
        if results['test']['ordinary']!=json.loads((old/'test_report.json').read_text())['gru']: raise ValueError('Baseline replay mismatch')
        if sha(old/'gru/best.pt')!=baseline_hash: raise ValueError('Baseline checkpoint changed')
        progress(status='complete',stage='complete',finished=time.time(),baseline_replay_exact=True,scaler_reload_verified=True)
        print('Complete; control exactly reproduced, scaler bundled and verified, old weights unchanged.',flush=True)
    except BaseException as exc:
        progress(status='failed',error=f'{type(exc).__name__}: {exc}'); raise


if __name__=='__main__': main()
