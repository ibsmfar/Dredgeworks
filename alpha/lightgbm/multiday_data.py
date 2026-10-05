"""Frozen multi-day cohort and resumable read-only archive preparation."""
import os
os.environ['OMP_NUM_THREADS']='2';os.environ['OPENBLAS_NUM_THREADS']='2'
import json,hashlib,random,time,struct
from pathlib import Path
from datetime import date,timedelta
from zoneinfo import ZoneInfo
import numpy as np
import torch
from alpha.gru.cohort_preflight import candidates,reference
from alpha.gru.archive import CoinSource,helpers
from alpha.gru.quiet import prepare
from alpha.lightgbm.fixed_trial import extras,sha,ROOT
OUT=ROOT/'alpha/generated/multiday_lightgbm_20261001_v1'
NAMES=['transaction_size_vs_prior_mean120_log1p','volume_rate30_vs_prior120_log1p','transaction_rate30_vs_prior120_log1p','no_prior_activity120','transaction_size_vs_prior_reserve_log1p']

def write(n,d):
 p=OUT/n;p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_suffix(p.suffix+'.tmp');tmp.write_text(json.dumps(d,indent=2,allow_nan=False)+'\n');tmp.replace(p)
def days(a,b):
 a=date.fromisoformat(a);b=date.fromisoformat(b)
 return [(a+timedelta(days=i)).isoformat() for i in range((b-a).days+1)]
DATES={'train':days('2026-08-10','2026-08-23'),'validation':days('2026-08-25','2026-08-28'),'test':days('2026-08-30','2026-09-02')}
def freeze():
 p=OUT/'candidates.json'
 if p.exists():return json.loads(p.read_text())
 result={}
 from datetime import datetime
 for split,ds in DATES.items():
  result[split]={}
  for day in ds:
   bins=[[] for _ in range(6)]
   for ws in candidates(day):
    h=datetime.fromtimestamp(ws[0]['migrated_epoch'],ZoneInfo('America/Toronto')).hour
    bins[h//4].append(ws)
   for rows in bins:rows.sort(key=lambda ws:hashlib.sha256(('alpha-multiday-20261001:'+ws[0]['mint']).encode()).hexdigest())
   ordered=[]
   for i in range(max(map(len,bins))):
    ordered.extend(rows[i] for rows in bins if i<len(rows))
   result[split][day]=ordered
 write('candidates.json',result);return result

def index(day,policy):
 s=helpers();p=OUT/'indexes'/f'{policy}.json'
 m=s.validate_existing(s.ARCHIVE,policy,date.fromisoformat(day),deep=False);file=s.ARCHIVE/'raw_day_shards'/policy/day/m['shard']['file'];stat=file.stat()
 if p.exists():
  old=json.loads(p.read_text())
  if old['bytes']!=stat.st_size or old['mtime_ns']!=stat.st_mtime_ns:raise ValueError('Indexed archive changed')
  return {int(k):[(n,file,o) for n,o in v] for k,v in old['locations'].items()}
 locations={};offset=0;count=0
 with file.open('rb',buffering=0) as f:
  while offset<stat.st_size:
   f.seek(offset);raw=f.read(s.PREFIX.size)
   if len(raw)!=s.PREFIX.size:raise ValueError('Truncated shard prefix')
   magic,hs,ps=s.PREFIX.unpack(raw)
   if magic!=s.MAGIC or hs>1000000 or ps>512*1024**2:raise ValueError('Invalid record header')
   h=json.loads(f.read(hs));locations.setdefault(h['window_id'],[]).append([h['page_ordinal'],offset]);offset+=s.PREFIX.size+hs+ps+s.DIGEST_BYTES;count+=1
   if count%500==0:write('data_status.json',dict(status='indexing',day=day,policy=policy,records=count,offset=offset,bytes=stat.st_size,pid=os.getpid(),updated=time.time()))
 if offset!=stat.st_size or count!=m['records']:raise ValueError('Archive index count/size mismatch')
 write(f'indexes/{policy}.json',dict(bytes=stat.st_size,mtime_ns=stat.st_mtime_ns,manifest_sha256=sha(file.parent/'archive.manifest.json'),locations=locations))
 return {k:[(n,file,o) for n,o in v] for k,v in locations.items()}

def context(x,ts,ends,txsize,begin):
 n=len(x);ii=np.arange(n);q=np.expm1(x[:,1].astype(float));pref=np.r_[0.,np.cumsum(q)];pc=np.r_[0.,np.cumsum(ends)];pt=np.r_[0.,np.cumsum(txsize)]
 left=np.searchsorted(ts,ts-120,side='right');before=np.where(ends,begin,ii+1);left=np.minimum(left,before)
 cnt=pc[before]-pc[left];total=pt[before]-pt[left];mean=np.divide(total,cnt,out=np.zeros(n),where=cnt>0)
 size=np.divide(txsize,mean,out=np.full(n,np.nan),where=mean>1e-9)
 b30=np.minimum(np.searchsorted(ts,ts-30,side='right'),ii+1);b150=np.minimum(np.searchsorted(ts,ts-150,side='right'),b30)
 recent=pref[ii+1]-pref[b30];previous=pref[b30]-pref[b150]
 vr=np.divide(recent*4,previous,out=np.full(n,np.nan),where=previous>1e-9)
 nc=pc[ii+1]-pc[b30];oc=pc[b30]-pc[b150];cr=np.divide(nc*4,oc,out=np.full(n,np.nan),where=oc>0)
 mark=np.maximum.accumulate(np.where(ends,ii,-1));previous_mark=np.r_[-1,mark[:-1]];res=np.full(n,np.nan);good=previous_mark>=0;res[good]=np.expm1(x[previous_mark[good],4].astype(float))
 dep=np.divide(txsize,res,out=np.full(n,np.nan),where=res>1e-9)
 return np.stack([np.log1p(size),np.log1p(np.maximum(vr,0)),np.log1p(np.maximum(cr,0)),cnt==0,np.log1p(dep)],axis=1).astype(np.float32)

def coin_arrays(source,fx):
 sizes=[];lengths=[];transactions=[]
 def factory():
  for tx in source.transactions():
   lengths.append(len(tx));sizes.append(sum(s.quote_amount*fx for s in tx));transactions.append(dict(time=tx[-1].timestamp,buy=tx[-1].buy,size=sizes[-1]));yield tx
 c=prepare(factory,source.coin['mint'],source.graduation,source.coverage_end,fx)
 x=c.x.numpy();real=np.flatnonzero(x[:,9]==1);ends=np.zeros(len(x),bool);txsize=np.zeros(len(x));begin=np.arange(len(x));offset=0
 for length,size in zip(lengths,sizes):
  end=real[offset+length-1];ends[end]=True;txsize[end]=size;begin[end]=real[offset];offset+=length
 assert offset==len(real) and ends.sum()==c.audit['transactions']
 ts=np.rint(x[:,5].astype(float)*43200).astype(np.int64)
 z=np.concatenate((x,extras(x,ts,ends),context(x,ts,ends,txsize,begin)),axis=1);good=c.y.numpy()!=-100
 assert not np.isinf(z).any() and np.isfinite(z[:,:21]).all()
 return dict(x=z[good],y=c.y.numpy()[good],k=c.kinds.numpy()[good],age=ts[good]),dict(**c.audit,non_swap_transfers=source.non_swap_transfers,start=c.start,end=c.end,labels=int(good.sum()),missing_context=np.isnan(z[good]).sum(0).tolist())

def prepare_split(split):
 torch.set_num_threads(2);frozen=freeze();existing=json.loads((OUT/'cohort.json').read_text()) if (OUT/'cohort.json').exists() else {};existing.setdefault(split,{})
 # Do not prepare reserved labels until selection is irrevocably saved.
 if split=='test' and (OUT/'structural_review_hold.json').exists():raise ValueError('Reserved evaluation held for user-directed gain-focused structural review; preserve hold')
 if split=='test' and not (OUT/'selection.json').exists():raise ValueError('Reserved labels forbidden before selection')
 for day in DATES[split]:
  existing[split].setdefault(day,[]);selected=existing[split][day];done={r['mint'] for r in selected};excluded=json.loads((OUT/'exclusions.json').read_text()) if (OUT/'exclusions.json').exists() else [];rejected={r['mint'] for r in excluded};fx,_=reference(day,OUT);indices={}
  for rank,ws in enumerate(frozen[split][day]):
   if len(selected)>=100:break
   coin=ws[0];mint=coin['mint']
   if mint in done or mint in rejected:continue
   if __import__('shutil').disk_usage(OUT).free<10*1024**3:raise OSError('Local free-space reserve <10 GiB')
   s=helpers()
   if s.normalize_quote_mint(coin['quote_mint'])!=s.WSOL_MINT:
    excluded.append(dict(split=split,day=day,mint=mint,reason='unsupported_non_SOL_quote'));write('exclusions.json',excluded);continue
   loc={}
   for w in ws:
    policy=w['policy_version']
    if policy not in indices:indices[policy]=index(day,policy)
    loc[w['id']]=indices[policy].get(w['id'],[])
   source=CoinSource(day,coin,ws,loc);it=source.transactions()
   try:first=next(it,None)
   finally:it.close()
   if not first:raise ValueError('Missing opening swap '+mint)
   if any((v.quote_lamports or 0)>=100000000000 for v in first if v.buy):
    excluded.append(dict(split=split,day=day,mint=mint,reason='opening_buy_ge_100_SOL'));write('exclusions.json',excluded);continue
   write('data_status.json',dict(status='decoding',split=split,day=day,mint=mint,completed=len(selected),pid=os.getpid(),updated=time.time()))
   path=OUT/'coins'/f'{mint}.npz';meta=path.with_suffix('.json')
   if path.exists() and meta.exists():audit=json.loads(meta.read_text());assert sha(path)==audit['sha256']
   else:
    arrays,audit=coin_arrays(source,fx);path.parent.mkdir(exist_ok=True);np.savez(path,**arrays);audit.update(sha256=sha(path),mint=mint,day=day);meta.write_text(json.dumps(audit,indent=2)+'\n')
   selected.append(dict(mint=mint,day=day,rank=rank,path=str(path),start=source.graduation,end=source.coverage_end,sha256=sha(path)));write('cohort.json',existing)
   print(f'{split} {day}: {len(selected)}/100 {mint}',flush=True)
  if len(selected)!=100:raise ValueError('Insufficient eligible coins '+day)
  print('Day complete',split,day,flush=True)
 if split=='validation':assert max(r['end'] for rows in existing['train'].values() for r in rows)<min(r['start'] for rows in existing['validation'].values() for r in rows)
 if split=='test':assert max(r['end'] for rows in existing['validation'].values() for r in rows)<min(r['start'] for rows in existing['test'].values() for r in rows)
 write('data_status.json',dict(status='complete',split=split,pid=os.getpid(),updated=time.time()))
if __name__=='__main__':
 import sys
 prepare_split(sys.argv[1])
