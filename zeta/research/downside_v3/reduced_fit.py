"""Authorized local-only 6423-coin subset of the preserved Zeta 3 protocol.

No preparation or archive access. Reuses pinned fit/evaluation logic, replacing
only full-cohort matrix parity with exact retained-row parity and truthful counts.
"""
import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):
    os.environ[key]='2'
import ast, copy, fcntl, inspect, json, sys, time, traceback
from pathlib import Path
import numpy as np
from . import run as base
PREP=base.OUT
OUT=base.ROOT/'zeta/generated/zeta_3_20261010_reduced_v1'
SPEC=None

def local(path):
    path=Path(path).resolve()
    if str(path).startswith('/Volumes/'):
        raise RuntimeError('External drive access prohibited')
    return path

def audit(event,args):
    if event=='open' and args and isinstance(args[0],(str,bytes,os.PathLike)):
        local(os.fsdecode(args[0]))
sys.addaudithook(audit)

def protocol():
    global SPEC
    if SPEC is not None:return SPEC
    original=base.read(PREP/'PROTOCOL.json')
    if base.sha(Path(base.__file__))!=original['run_code_sha256'] or base.sha(Path(base.__file__).with_name('core.py'))!=original['core_code_sha256']:
        raise ValueError('Pinned original code changed')
    spec=copy.deepcopy(original)
    retained={};excluded=[];ordinal_notes=[]
    deferred=base.read(PREP/'DEFERRED_SHARD.json')['deferred']
    for split,rows in original['cohorts'].items():
        retained[split]=[]
        for ordinal,row in enumerate(rows):
            meta=PREP/'severity'/f"{row['mint']}.json"
            if meta.exists():
                d=base.read(meta)
                if d['split']!=split or d['mint']!=row['mint']:
                    raise ValueError('Checkpoint identity mismatch')
                if d['ordinal']!=ordinal:
                    shifted=ordinal-sum(x['split']==split and x['original_ordinal']<ordinal for x in deferred)
                    if d['ordinal']!=shifted:raise ValueError('Unexplained checkpoint ordinal mismatch')
                    ordinal_notes.append(dict(mint=row['mint'],split=split,original_ordinal=ordinal,recorded_ordinal=d['ordinal'],cause='Earlier single-shard deferral enumerated filtered cohort; exact original-row parity still required'))
                retained[split].append(row)
            else:excluded.append(dict(split=split,original_ordinal=ordinal,**row))
    counts={k:len(v) for k,v in retained.items()}
    if counts!={'train':4992,'selection':468,'evaluation':963} or len(excluded)!=77:
        raise ValueError(f'Unexpected authorized subset: {counts}')
    spec.update(name='Zeta 3.0 - authorized 6423-coin subset',at=time.time(),cohorts=retained,
        original_protocol_sha256=base.sha(PREP/'PROTOCOL.json'),preparation_root=str(PREP),
        original_scope_counts={k:len(v) for k,v in original['cohorts'].items()},scope_counts=counts,
        excluded_coins=excluded,checkpoint_ordinal_notes=ordinal_notes,authorization='User explicitly authorized excluding all 77 pending coins and training locally, October 10 2026.',
        local_only=True,reduced_runner_sha256=base.sha(__file__))
    spec['limitations']+=['77 unavailable original coins excluded; missingness may bias comparisons.',
        'Frozen baseline trained on original 5000 coins; new fits train on 4992. Evaluations use identical retained coins.',
        'Only retained Aug23 coins select policies; Aug22 retained coins remain preparation artifacts.']
    path=OUT/'PROTOCOL.json'
    if path.exists():
        saved=base.read(path)
        for key in ('cohorts','excluded_coins','reduced_runner_sha256','original_protocol_sha256'):
            if saved[key]!=spec[key]:raise ValueError(f'Resume protocol changed: {key}')
        spec=saved
    else:base.write(path,spec)
    SPEC=spec
    return spec

_original_matrix=base.matrix

def matrix(rows):
    base.OUT=PREP
    try:return _original_matrix(rows)
    finally:base.OUT=OUT

def retained_parity(train,spec):
    originals={k:np.load(local(base.TUNE/'data/train2'/f'{k}.npy'),mmap_mode='r') for k in ('x','y','k','ids')}
    full=base.read(PREP/'PROTOCOL.json')['cohorts']['train']
    lookup={r['mint']:i for i,r in enumerate(full)}
    original_ids=originals['ids'];offset=0
    for new_id,row in enumerate(spec['cohorts']['train']):
        old_id=lookup[row['mint']]
        lo=int(np.searchsorted(original_ids,old_id,side='left'));hi=int(np.searchsorted(original_ids,old_id,side='right'))
        n=hi-lo
        if n!=base.read(PREP/'severity'/f"{row['mint']}.json")['rows']:raise ValueError('Original row count mismatch')
        for key in ('x','y','k'):
            np.testing.assert_array_equal(train[key][offset:offset+n],originals[key][lo:hi])
        np.testing.assert_array_equal(train['ids'][offset:offset+n],np.full(n,new_id,np.int32))
        offset+=n
    if offset!=len(train['y']):raise ValueError('Retained training matrix length mismatch')
    base.write(OUT/'TRAIN_MATRIX_PARITY.json',dict(at=time.time(),rows=offset,coins=len(spec['cohorts']['train']),
        exact_retained_original_rows=True,exact_original_matrix=False,ids_remapped_to_contiguous_retained_coin_order=True))

def validate_checkpoints(spec):
    counts={};total_rows=0
    for split,rows in spec['cohorts'].items():
        nrows=0
        for row in rows:
            src=local(base.SOURCE/'coins'/f"{row['mint']}.npz")
            dest=local(PREP/'severity'/src.name);meta=base.read(dest.with_suffix('.json'))
            old=base.read(src.with_suffix('.json'))
            if base.sha(src)!=meta['source_sha256'] or meta['source_sha256']!=old['sha256'] or base.sha(dest)!=meta['sha256']:
                raise ValueError('Checkpoint/source digest mismatch')
            if meta['features_verified']!=meta['rows'] or meta['labels_verified']!=meta['rows']:
                raise ValueError('Checkpoint parity missing')
            with np.load(src) as z,np.load(dest) as v:
                if len(z['barrier'])!=meta['rows']:raise ValueError('Checkpoint row count mismatch')
                np.testing.assert_allclose(v['multiplier'],base.multipliers(z['outcome'],v['worst_return']),rtol=1e-12,atol=1e-12)
            nrows+=meta['rows']
        counts[split]=dict(coins=len(rows),rows=nrows);total_rows+=nrows
        base.pulse('validating_local_checkpoints',split=split,completed=sum(x['coins'] for x in counts.values()),total=6423)
    if base.sha(local(spec['original_model']))!=spec['original']['model_sha256']:raise ValueError('Frozen baseline model digest mismatch')
    base.write(OUT/'DATA_READY.json',dict(at=time.time(),completed=6423,total=6423,original_total=6500,excluded=77,
        counts=counts,rows=total_rows,all_checkpoint_digests_verified=True,protocol_sha256=base.sha(OUT/'PROTOCOL.json')))

class FitAdapter(ast.NodeTransformer):
    def visit_Constant(self,node):
        if type(node.value) is int and node.value in (5000,500,1000,6500):
            return ast.copy_location(ast.Constant({5000:4992,500:468,1000:963,6500:6423}[node.value]),node)
        return node

def adapted_fit():
    source=inspect.getsource(base.fit)
    start=source.index(' # Exact original training row order and feature/label parity.')
    end=source.index(' for variant in spec[\'variants\']:',start)
    source=source[:start]+' retained_parity(train,spec)\n'+source[end:]
    tree=FitAdapter().visit(ast.parse(source));ast.fix_missing_locations(tree)
    base.write(OUT/'FIT_ADAPTATION.json',dict(at=time.time(),original_fit_sha256=__import__('hashlib').sha256(inspect.getsource(base.fit).encode()).hexdigest(),
        changes=['Retained original-row matrix parity, contiguous retained coin IDs','Scope counts 4992/468/963; total6423'],
        unchanged=['features','binary labels','four-second severity','weight formulas','parameters','550 rounds','two variants','cutoff objective','economic proxy assumptions']))
    scope=dict(base.__dict__,retained_parity=retained_parity)
    exec(compile(tree,__file__,'exec'),scope)
    return scope['fit']

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    with (PREP/'run.lock').open('a') as prep_lock,(OUT/'run.lock').open('a') as lock:
        fcntl.flock(prep_lock,fcntl.LOCK_EX|fcntl.LOCK_NB);fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        base.OUT=OUT;base.protocol=protocol;base.matrix=matrix
        base.write(OUT/'process.json',dict(pid=os.getpid(),at=time.time(),command=sys.argv,action='local_only_reduced_fit'))
        try:
            spec=protocol();validate_checkpoints(spec);adapted_fit()()
        except Exception as error:
            base.write(OUT/'ERROR.json',dict(at=time.time(),type=type(error).__name__,message=str(error),traceback=traceback.format_exc()))
            base.pulse('error',error_type=type(error).__name__);raise
if __name__=='__main__':main()
