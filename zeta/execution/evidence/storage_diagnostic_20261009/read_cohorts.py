import datetime, json, pathlib, subprocess, sys, time, traceback
ROOT=pathlib.Path('/Users/ibrahim/anon_code/kill_trenches')
sys.path.insert(0,str(ROOT/'ml_pipeline'))
ARCHIVE=pathlib.Path('/Users/ibrahim/Documents/Coins/seagate_readonly_test/ML/raw_day_shards')

def stamp(): return datetime.datetime.now(datetime.timezone.utc).isoformat()
def save(path,data):
    temp=path.with_suffix('.tmp');temp.write_text(json.dumps(data,indent=2));temp.replace(path)

if len(sys.argv)>1 and sys.argv[1]=='worker':
    from sharded_spool_v3 import decode_record
    row=json.loads(pathlib.Path(sys.argv[2]).read_text())[int(sys.argv[3])]
    count=total=0
    for window in row['windows']:
        folder=ARCHIVE/window['policy']/row['day']
        context=dict(policy=window['policy'],day=row['day'],window_id=window['id'],phase='manifest')
        print(json.dumps(context),flush=True)
        try:
            manifest=json.loads((folder/'archive.manifest.json').read_bytes())
            path=folder/manifest['shard']['file'];context.update(path=str(path),phase='open')
            print(json.dumps(context),flush=True)
            with path.open('rb') as handle:
                for page,offset in window['locations']:
                    context.update(offset=offset,page=page,phase='read_record')
                    print(json.dumps(context),flush=True)
                    header,payload,size=decode_record(handle,offset)
                    if header['window_id']!=window['id'] or header['page_ordinal']!=page:raise ValueError('Local index/record identity mismatch')
                    count+=1;total+=size
        except Exception as error:
            print(json.dumps(dict(context,error_type=type(error).__name__,error=str(error))),flush=True)
            sys.exit(1)
    print(json.dumps(dict(ok=True,records=count,bytes=total)),flush=True)
    sys.exit(0)

out=pathlib.Path(sys.argv[1]);out.mkdir(parents=True,exist_ok=True)
mount=subprocess.check_output(['mount'],text=True)
assert any(' on /Users/ibrahim/Documents/Coins/seagate_readonly_test ' in line and 'read-only' in line and 'ufsd_NTFS' in line for line in mount.splitlines()),'Expected Paragon read-only mount absent'
spec=json.loads((ROOT/'zeta/generated/zeta_3_20261009_v1/PROTOCOL.json').read_text())
old=json.loads((ROOT/'zeta/generated/zeta_scale_20261003_v1/protocol.json').read_text())
bases=[ROOT/p for p in ['zeta/generated/zeta_3_20261009_v1/indexes','zeta/generated/zeta_scale_20261003_v1/indexes','alpha/generated/multiday_lightgbm_20261001_v1/indexes','zeta/generated/zeta_v2_setup/indexes']]
indexes={};lookup={(split,day,ws[0]['mint']):ws for split in spec['cohorts'] for day,all_ws in old[split].items() for ws in all_ws};plan=[]
for split,rows in spec['cohorts'].items():
    for ordinal,row in enumerate(rows):
        windows=[]
        for w in lookup[split,row['day'],row['mint']]:
            policy=w['policy_version']
            if policy not in indexes:indexes[policy]=json.loads(next(b/(policy+'.json') for b in bases if (b/(policy+'.json')).exists()).read_text())
            windows.append(dict(policy=policy,id=w['id'],locations=sorted(indexes[policy]['locations'][str(w['id'])])))
        plan.append(dict(split=split,ordinal=ordinal+1,mint=row['mint'],day=row['day'],windows=windows))
planfile=out/'PLAN.json';save(planfile,plan)
save(out/'PROTOCOL.json',dict(started=stamp(),total=len(plan),order='Original train5000 then selection500 then evaluation1000',driver='Paragon ufsd_NTFS read-only',operation='Read archived compressed records and verify embedded checksums; no decompression, features, labels or fits',stop_on_first_error=True,per_coin_timeout_seconds=30,cache_limitation='OS/driver cache may serve some reads; success does not prove media health'))
start=time.monotonic();completed=records=total_bytes=0
save(out/'process.json',dict(pid=__import__('os').getpid(),started=stamp(),command=sys.argv))
with (out/'events.jsonl').open('a',buffering=1) as events:
    for i,row in enumerate(plan):
        save(out/'status.json',dict(at=stamp(),stage='reading',completed=completed,total=len(plan),records=records,bytes=total_bytes,elapsed_seconds=time.monotonic()-start,current=dict(number=i+1,split=row['split'],ordinal=row['ordinal'],mint=row['mint'],day=row['day'])))
        try:
            r=subprocess.run([sys.executable,'-u',__file__,'worker',str(planfile),str(i)],capture_output=True,text=True,timeout=30)
            detail=json.loads(r.stdout.splitlines()[-1]) if r.stdout else dict(stderr=r.stderr[-1500:])
            if r.returncode:raise RuntimeError(json.dumps(detail))
        except Exception as error:
            if isinstance(error,subprocess.TimeoutExpired):
                raw=error.stdout or b'';raw=raw.decode(errors='replace') if isinstance(raw,bytes) else raw
                detail=dict(timeout_seconds=30,last_read_context=raw.splitlines()[-1] if raw else None)
            failure=dict(at=stamp(),stage='error',completed=completed,total=len(plan),coin_number=i+1,coin=row,detail=detail,error_type=type(error).__name__,elapsed_seconds=time.monotonic()-start)
            save(out/'ERROR.json',failure);save(out/'status.json',failure);events.write(json.dumps(failure)+'\n');print(json.dumps(failure),flush=True);sys.exit(1)
        completed+=1;records+=detail['records'];total_bytes+=detail['bytes']
        events.write(json.dumps(dict(at=stamp(),coin_number=i+1,split=row['split'],mint=row['mint'],day=row['day'],**detail))+'\n')
    finish=dict(at=stamp(),stage='complete',completed=completed,total=len(plan),records=records,bytes=total_bytes,elapsed_seconds=time.monotonic()-start)
    save(out/'COMPLETE.json',finish);save(out/'status.json',finish);print(json.dumps(finish),flush=True)
