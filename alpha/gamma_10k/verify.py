"""Additional held-out-tape and matched-control verification; no fitting."""
import json
import numpy as np
from .pilot import OUT,BASE,HISTORY
from alpha.barrier_lightgbm.small_trial import write

def run():
    protocol=json.loads((OUT/'protocol.json').read_text());records=[]
    for split in ('round_selection','threshold_selection','later_validation'):
        d=dict(np.load(OUT/f'{split}.npz'));old=dict(np.load(BASE/f'{split}.npz'))
        for i,row in enumerate(protocol['splits'][split]):
            src=dict(np.load(row['path']));eligible=np.flatnonzero(src['age']<row['end']-row['start']-600)
            oldm=old['ids']==i
            np.testing.assert_array_equal(old['age'][oldm],src['age'][eligible])
            m=d['ids']==i;pos=np.searchsorted(eligible,d['source_index'][m]);np.testing.assert_array_equal(eligible[pos],d['source_index'][m])
            np.testing.assert_array_equal(old['barrier'][oldm][pos],d['barrier'][m])
            control=np.load(HISTORY/'coins'/f"{row['mint']}.npz")['transaction'][pos]
            delta=np.abs(control-d['control'][m]);delta=np.nan_to_num(delta)
            records.append(dict(split=split,mint=row['mint'],rows=int(m.sum()),max_control_feature_delta=float(delta.max()) if delta.size else 0))
    write(OUT/'matched_source_checks.json',records)
    print('Matched labels verified;',max(r['max_control_feature_delta'] for r in records),'maximum reconstructed control feature difference')
if __name__=='__main__':run()
