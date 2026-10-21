"""Preserved Genesis cohort scored by the two fixed barrier classifiers."""
import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):
    os.environ[key]='2'
import fcntl
import time
import numpy as np
import lightgbm as lgb
from .pipeline import ROOT, OUT as TRAINING, read, write, sha

SOURCE=ROOT/'zeta/generated/zeta_unseen_20261004_v1'
OUT=ROOT/'zeta/generated/genesis_zeta_2_barrier_20261007_v1'


def score():
    OUT.mkdir(exist_ok=True)
    lock=(OUT/'score.lock').open('a')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    rows=read(SOURCE/'cohort.json')['evaluation']
    original=read(ROOT/'zeta/generated/zeta_unseen_replay_20261004_v1/cohort.json')
    if [r['mint'] for r in rows] != [r['mint'] for r in original] or len(rows)!=1000:
        raise ValueError('Genesis cohort differs')
    features=read(SOURCE/'protocol.json')['features']
    spec=read(TRAINING/'experiment.json')
    if features != spec['features']:
        raise ValueError('Feature order differs')
    models={};identity={}
    for variant in (1,2):
        folder=TRAINING/f'zeta_2_{variant}';report=read(folder/'TRAINED.json')
        path=folder/'model.txt'
        if sha(path)!=report['model_sha256']:
            raise ValueError('Classifier digest differs')
        models[variant]=lgb.Booster(model_file=str(path))
        identity[str(variant)]=dict(model=str(path),sha256=report['model_sha256'],
            cutoff=report['policy']['cutoff'],stop_loss=spec['stop_losses'][variant-1])
    manifest=dict(cohort_sha256=sha(SOURCE/'cohort.json'),features=features,
        models=identity,coins=1000,exposure='Previously exposed Genesis cohort; not untouched',
        retraining=False,folds=False,hyperparameter_tuning=False)
    existing=OUT/'scoring_protocol.json'
    if existing.exists() and read(existing)!=manifest:
        raise ValueError('Existing scoring identity differs')
    write(existing,manifest)
    parts={1:[],2:[]}
    for i,row in enumerate(rows):
        path=SOURCE/'coins'/f"{row['mint']}.npz"
        if sha(path)!=row['sha256']:
            raise ValueError('Genesis feature digest differs')
        with np.load(path) as z:
            for variant,model in models.items():
                parts[variant].append(model.predict(z['x'],num_threads=2))
        if (i+1)%100==0:
            value=dict(at=time.time(),pid=os.getpid(),stage='scoring_genesis',completed=i+1,total=1000)
            write(OUT/'status.json',value);print(value,flush=True)
    for variant in (1,2):
        np.savez_compressed(OUT/f'zeta_2_{variant}_predictions.npz',p=np.concatenate(parts[variant]))
    write(OUT/'cohort.json',rows)
    value=dict(at=time.time(),stage='genesis_scored_replay_remaining',coins=1000,
        rows=sum(len(p) for p in parts[1]),models=identity)
    write(OUT/'SCORED.json',value);write(OUT/'status.json',value)
    print(value,flush=True)


if __name__=='__main__':score()
