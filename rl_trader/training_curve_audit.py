"""Read-only checkpoint learning curve on TRAINING coins, never test selection."""
import hashlib
import json
import os
import time
from pathlib import Path

import numpy as np
import torch

from .cli import _load_policy, verified_partition
from .corpus_queue import atomic_json
from .learning_audit import trace_policy
from .scaler import FeatureScaler
from .trajectory import TrajectoryStore


def main():
    repo=Path(__file__).resolve().parent.parent
    run=repo/'data/rl_coin_agent_v6/training/cohort_seed7'
    out=repo/'data/rl_diagnostics/real_training_curve_v1'
    out.mkdir(parents=True,exist_ok=False)
    manifest_path=repo/'data/rl_coin_agent_v6/split_cohort_v1.json'
    files={f'step{(i+1)*1000}':run/f'models/cycle-{i:04d}.pt' for i in range(3)}
    protected=run/'models/final.pt'
    paths=dict(files,protected_final=protected,scaler=run/'scaler.npz',split=manifest_path)
    hashes={k:hashlib.sha256(p.read_bytes()).hexdigest() for k,p in paths.items()}
    previous=json.loads((run/'learning_audit_v1/protocol.json').read_text())
    assert hashes['protected_final']==previous['checkpoint_sha256']
    assert hashes['scaler']==previous['scaler_sha256']
    assert hashes['split']==previous['split_sha256']
    atomic_json(out/'protocol.json',dict(partition='train',hashes=hashes,optimizer=False,
        purpose='Diagnose training progression, not select a checkpoint or report a new out-of-sample result.',
        checkpoints=[1000,2000,3000],existing_initial_final='Frozen prior training-only audit',
        constraints='No test/development evaluation, no new rewards/trades/training, no deployment.'))
    torch.set_num_threads(1)
    scaler=FeatureScaler.load(run/'scaler.npz')
    models={}
    for name,path in files.items():
        models[name],env=_load_policy(path,len(scaler.feature_names),torch.device('cpu'))
    store=TrajectoryStore(repo/'data/rl_coin_agent_v6/frozen_cohort_v1')
    manifest=json.loads(manifest_path.read_text())
    rows=[]
    started=time.time()
    try:
        for t in verified_partition(store,manifest,'train'):
            row=dict(campaign_id=t.campaign_id,mint=t.mint)
            for name,model in models.items(): row[name]=trace_policy(t,model,env,scaler)
            rows.append(row)
            if len(rows)%10==0:
                state=dict(pid=os.getpid(),state='evaluating_train',coins=len(rows),updated_at_unix=time.time(),elapsed_seconds=time.time()-started)
                atomic_json(out/'status.json',state)
                print(json.dumps(state),flush=True)
        summary={}
        for name in models:
            values=np.asarray([r[name]['return_fraction'] for r in rows])
            summary[name]=dict(mean_return=float(values.mean()),median_return=float(np.median(values)),
                mean_log_return=float(np.log1p(np.maximum(values,-1+1e-12)).mean()),
                positive_coins=int((values>0).sum()),flat_coins=int((values==0).sum()),
                mean_target=float(np.mean([r[name]['mean_target'] for r in rows])))
        assert all(hashlib.sha256(paths[k].read_bytes()).hexdigest()==sha for k,sha in hashes.items())
        atomic_json(out/'RESULTS.json',dict(partition='train',per_campaign=rows,summary=summary,hashes_unchanged=True))
        state=dict(pid=os.getpid(),state='complete',coins=len(rows),elapsed_seconds=time.time()-started,summary=summary)
        atomic_json(out/'status.json',state)
        print(json.dumps(state),flush=True)
    finally:
        store.close()


if __name__=='__main__': main()
