"""Future recorded peaks at scorable transaction ends, excluding internal swaps."""
from collections import deque
import math
import numpy as np
from .triage import OUT,SEARCH,ages,setup
from .search_data import load_cache
from .run_quiet import write

def main():
    setup(); data=load_cache(SEARCH/'inputs.pt')[0][False]; result={}
    for split,coins in data.items():
        rows=[]
        for c in coins:
            ts=ages(c); p=c.x[:,7].double().numpy(); kinds=c.kinds.numpy(); y=c.y.numpy()
            tape=np.flatnonzero(kinds==0); origins=np.flatnonzero((kinds==0)&(y!=-100))
            queue=deque(); right=0; hits=missed=0
            for i in origins:
                while right<len(tape) and ts[tape[right]]<=ts[i]+300:
                    j=tape[right]
                    while queue and p[queue[-1]]<=p[j]: queue.pop()
                    queue.append(j); right+=1
                while queue and queue[0]<i: queue.popleft()
                hit=bool(queue and p[queue[0]]-p[i]>=math.log1p(.2))
                hits+=int(hit); missed+=int(hit and y[i]!=4)
            rows.append(dict(mint=c.mint,active_origins=len(origins),peak_ge20=hits,peak_ge20_endpoint_below20=missed,
                             missed_share=missed/len(origins) if len(origins) else None))
        eligible=[r for r in rows if r['active_origins']]
        result[split]=dict(per_coin=rows,equal_coin_peak_hit_endpoint_miss_share=sum(r['missed_share'] for r in eligible)/len(eligible),
                          pooled_peak_count=sum(r['peak_ge20'] for r in rows),pooled_peak_endpoint_miss_count=sum(r['peak_ge20_endpoint_below20'] for r in rows))
    result['policy']='Maximum only at scorable real transaction ends. No internal-swap peaks. Zero-output final events excluded; no new price required there, but rare mixed zero-output transactions are not independently reconstructed here.'
    result['test_loaded']=False
    write(OUT/'transaction_end_path_audit.json',result)
    print({s:r['equal_coin_peak_hit_endpoint_miss_share'] for s,r in result.items() if s in ('train','validation')})

if __name__=='__main__': main()
