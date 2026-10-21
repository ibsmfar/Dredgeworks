import datetime, hashlib, json, pathlib, subprocess, sys, time

ROOT = pathlib.Path('/Users/ibrahim/anon_code/kill_trenches')
OUT = pathlib.Path(__file__).parent
ARCHIVE = pathlib.Path('/Volumes/Seagate Backup Plus Drive/ML/raw_day_shards')

def stamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()

if len(sys.argv) > 1 and sys.argv[1] == 'read':
    sys.path.insert(0, str(ROOT/'ml_pipeline'))
    from sharded_spool_v3 import decode_record
    policy, day, offset = sys.argv[2:]
    folder = ARCHIVE/policy/day
    manifest = json.loads((folder/'archive.manifest.json').read_bytes())
    with (folder/manifest['shard']['file']).open('rb') as handle:
        header, payload, size = decode_record(handle, int(offset))
    print(json.dumps({'window':header['window_id'], 'bytes':size, 'payload_sha256':hashlib.sha256(payload).hexdigest()}))
    sys.exit(0)

spec = json.loads((ROOT/'zeta/generated/zeta_3_20261009_v1/PROTOCOL.json').read_text())
original = json.loads((ROOT/'zeta/generated/zeta_scale_20261003_v1/protocol.json').read_text())
targets=[]
for ordinal in [4656,4661,4683,4746,4800,4900,4999]:
    row=spec['cohorts']['train'][ordinal]
    windows=next(w for w in original['train'][row['day']] if w[0]['mint']==row['mint'])
    for w in windows:
        policy=w['policy_version']
        index=None
        for base in ['zeta/generated/zeta_scale_20261003_v1/indexes','alpha/generated/multiday_lightgbm_20261001_v1/indexes','zeta/generated/zeta_v2_setup/indexes']:
            f=ROOT/base/(policy+'.json')
            if f.exists():
                index=json.loads(f.read_text());break
        if index:
            targets.extend([{'policy':policy,'day':row['day'],'offset':offset} for _,offset in index['locations'][str(w['id'])]])
if not targets: raise RuntimeError('No preserved page indexes found')
start=time.monotonic(); baseline={}; count=0; failures=0; changes=0; last=None
with (OUT/'events.jsonl').open('a',buffering=1) as log:
    while time.monotonic()-start < 300:
        event={'at':stamp(),'elapsed':time.monotonic()-start,'kind':'sample'}
        try:
            usb=subprocess.run(['ioreg','-p','IOUSB','-w','0'],capture_output=True,text=True,timeout=3).stdout
            event['usb']=[s.strip() for s in usb.splitlines() if 'BUP Slim' in s]
            mounts=subprocess.run(['mount'],capture_output=True,text=True,timeout=3).stdout
            event['mount']=[s for s in mounts.splitlines() if ' on /Volumes/Seagate Backup Plus Drive ' in s]
            state=(event['usb'],event['mount'])
            if last is not None and state!=last:changes+=1;event['connection_changed']=True
            last=state
            target=targets[count%len(targets)];event['target']=target
            t=time.monotonic()
            result=subprocess.run([sys.executable,__file__,'read',target['policy'],target['day'],str(target['offset'])],capture_output=True,text=True,timeout=8)
            event['read_seconds']=time.monotonic()-t
            event['read_ok']=result.returncode==0
            if result.returncode:
                failures+=1;event['error']=result.stderr[-1500:]
            else:
                decoded=json.loads(result.stdout);event['record']=decoded
                key=(target['policy'],target['offset']);old=baseline.setdefault(key,decoded['payload_sha256'])
                if old!=decoded['payload_sha256']:failures+=1;event['digest_changed']=True
        except Exception as error:
            failures+=1;event['error']=str(error)
        count+=1;log.write(json.dumps(event)+'\n')
        summary={'at':stamp(),'running':True,'elapsed':time.monotonic()-start,'samples':count,'failures':failures,'usb_mount_changes':changes,'distinct_verified_records':len(baseline),'planned_seconds':300,'read_only':True}
        (OUT/'status.json').write_text(json.dumps(summary,indent=2))
        time.sleep(2)
    summary.update(at=stamp(),running=False,elapsed=time.monotonic()-start)
    (OUT/'status.json').write_text(json.dumps(summary,indent=2))
    (OUT/'COMPLETE.json').write_text(json.dumps(summary,indent=2))
    print(json.dumps(summary))
