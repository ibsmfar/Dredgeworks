"""Copy exact selected compressed archive records; use cohort without external disk."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
from .archive import CoinSource,helpers
from .run_trial import write


def sources(folder,split,*,_checking=False):
    folder=Path(folder).resolve()
    manifest=json.loads((folder/'manifest.json').read_text())
    if manifest['status']!='verified' and not (_checking and manifest['status']=='verifying'):
        raise ValueError('Local copy not verified')
    for row in manifest['splits'][split]['coins']:
        path=folder/row['file']
        if path.stat().st_size!=row['bytes']: raise ValueError('Local file size changed')
        locations={int(k):[(n,path,o) for n,o in v] for k,v in row['locations'].items()}
        yield CoinSource(manifest['splits'][split]['day'],row['coin'],row['windows'],locations),row


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--copy',action='store_true')
    args=parser.parse_args()
    if not args.copy: parser.error('--copy required')
    s=helpers(); pre=s.HERE/'generated/multicoin_100_50_50_preflight_v2'
    out=s.HERE/'generated/emerald_cohort_200_local'
    report=json.loads((pre/'status.json').read_text())
    if report['status']!='passed': raise ValueError('Preflight incomplete')
    plans=[]; indices={}; total=0
    for split,data in report['splits'].items():
        for row in data['coins']:
            records=[]
            for w in row['windows']:
                policy=w['policy_version']
                if policy not in indices: indices[policy]=json.loads((pre/f'{policy}_offsets.json').read_text())
                idx=indices[policy]; path=Path(idx['shard'])
                if path.stat().st_size!=idx['size'] or path.stat().st_mtime_ns!=idx['mtime_ns']:
                    raise ValueError('Source shard changed')
                with path.open('rb') as f:
                    for n,offset in idx['locations'][str(w['id'])]:
                        f.seek(offset); magic,hs,ps=s.PREFIX.unpack(f.read(s.PREFIX.size))
                        if magic!=s.MAGIC: raise ValueError('Invalid source prefix')
                        size=s.PREFIX.size+hs+ps+s.DIGEST_BYTES
                        records.append((w['id'],n,path,offset,size)); total+=size
            plans.append((split,data['day'],row,records))
    if shutil.disk_usage(s.HERE).free<total+2*1024**3: raise OSError('Insufficient free space plus 2 GiB margin')
    print(f'Copying {len(plans)} coins, {total/1e9:.3f} GB of compressed records',flush=True)
    out.mkdir(exist_ok=False)
    manifest=dict(status='copying',total_bytes=total,splits={},source_preflight_sha256=hashlib.sha256((pre/'status.json').read_bytes()).hexdigest())
    write(out/'manifest.json',manifest)
    for i,(split,day,row,records) in enumerate(plans,1):
        path=out/f'{row["coin"]["mint"]}.hsp3'; locations={}; digest=hashlib.sha256()
        with path.open('xb') as dest:
            for wid,n,src,offset,size in records:
                with src.open('rb') as f:
                    h,_,_=s.decode_record(f,offset) # source checksum verification
                    if h['window_id']!=wid or h['page_ordinal']!=n: raise ValueError('Wrong source record')
                    f.seek(offset); raw=f.read(size)
                if len(raw)!=size: raise ValueError('Truncated source')
                locations.setdefault(str(wid),[]).append((n,dest.tell()))
                dest.write(raw); digest.update(raw)
        # Independently re-read copied bytes; do not trust the write buffer.
        check=hashlib.sha256()
        with path.open('rb') as f:
            for block in iter(lambda:f.read(8*1024**2),b''): check.update(block)
        if check.digest()!=digest.digest(): raise ValueError('Local copy checksum mismatch')
        local=dict(row,file=path.name,bytes=path.stat().st_size,sha256=check.hexdigest(),locations=locations)
        manifest['splits'].setdefault(split,dict(day=day,fx=report['splits'][split]['fx'],coins=[]))['coins'].append(local)
        write(out/'manifest.json',manifest)
        print(f'Copied and checksum verified {i}/{len(plans)}',flush=True)
    # Verify complete page chains, bounds and JSON decoding from local paths only.
    manifest['status']='verifying'; write(out/'manifest.json',manifest)
    try:
        pages=transactions=0
        for split in manifest['splits']:
            for source,_ in sources(out,split,_checking=True):
                for page in source.pages(): pages+=1; transactions+=len(page)
        manifest.update(local_pages_verified=pages,archived_transactions=transactions)
        shutil.copy2(pre/'status.json',out/'source_preflight.json')
        shutil.copy2(s.HERE/'gru/one_coin_trial_2026-09-18.json',out/'trial_config.json')
        for data in manifest['splits'].values(): shutil.copy2(pre/f'fx_{data["day"]}.json',out/f'fx_{data["day"]}.json')
    except BaseException:
        manifest['status']='verification_failed'; write(out/'manifest.json',manifest); raise
    manifest['status']='verified'; write(out/'manifest.json',manifest)
    print(f'Complete: {total} bytes, {pages} local pages verified, {transactions} archived transactions',flush=True)


if __name__=='__main__': main()
