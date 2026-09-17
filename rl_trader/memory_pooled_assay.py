"""D03c synthetic-only five-second pooling comparison."""
import hashlib
import json
from pathlib import Path
import time
import torch
from .config import AgentConfig
from .model import RecurrentDistributionalQ
from .memory_cue_assay import batch


def pool(x):
    b,d,s,f=x.shape
    assert s==30
    return x.reshape(b,d,6,5,f).mean(3)


def main():
    root=Path(__file__).resolve().parent.parent
    out=root/'data/rl_diagnostics/continuous_improvement_v1/d03c_pooled_assay'
    out.mkdir(exist_ok=False)
    files=['rl_trader/model.py','rl_trader/config.py','rl_trader/memory_cue_assay.py',
           'rl_trader/memory_pooled_assay.py','data/rl_diagnostics/continuous_improvement_v1/D03C_PLAN.md']
    (out/'protocol.json').write_text(json.dumps({'seeds':[7,17],'updates':300,
        'sources':{f:hashlib.sha256((root/f).read_bytes()).hexdigest() for f in files}},indent=2))
    torch.set_num_threads(2)
    for seed in (7,17):
        for early in (False,True):
            name=f'{"early" if early else "recent"}_seed{seed}'
            started=time.time();torch.manual_seed(seed)
            model=RecurrentDistributionalQ(3,2,5,AgentConfig())
            optimizer=torch.optim.AdamW(model.parameters(),lr=1e-4)
            generator=torch.Generator().manual_seed(seed+100)
            for step in range(300):
                x,p,y=batch(generator,early);q,_=model(pool(x),p)
                loss=torch.nn.functional.cross_entropy(q[:,-1].mean(-1),y)
                assert torch.isfinite(loss)
                optimizer.zero_grad();loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(),10);optimizer.step()
            generator=torch.Generator().manual_seed(seed+10000)
            full=reset=total=0;model.eval()
            with torch.no_grad():
                for _ in range(16):
                    x,p,y=batch(generator,early);x=pool(x)
                    q,_=model(x,p);r,_=model(x[:,-1:],p[:,-1:])
                    full+=(q[:,-1].mean(-1).argmax(-1)==y).sum().item()
                    reset+=(r[:,-1].mean(-1).argmax(-1)==y).sum().item();total+=len(y)
            report={'run':name,'full_accuracy':full/total,'reset_accuracy':reset/total,
                    'examples':total,'updates':300,'seconds':time.time()-started}
            with (out/f'{name}.json').open('x') as f:json.dump(report,f,indent=2)
            print(json.dumps(report),flush=True)
    (out/'COMPLETE').touch(exist_ok=False)


if __name__=='__main__':main()
