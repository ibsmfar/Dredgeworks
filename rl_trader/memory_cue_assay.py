"""Isolated synthetic architecture diagnostic, not trading-policy training."""
import hashlib
import json
from pathlib import Path
import time
import torch
from .config import AgentConfig
from .model import RecurrentDistributionalQ


def batch(generator, early, pairs=8):
    x=torch.zeros(pairs*2,180,3)
    noise=torch.randn(pairs,180,generator=generator)*.1
    x[:,:,2]=noise.repeat_interleave(2,dim=0)
    labels=torch.tensor([0,4]*pairs)
    start=0 if early else 175
    x[:,start:start+5,0]=torch.tensor([-1.,1.]*pairs)[:,None]
    x[:,start:start+5,1]=1
    return x.reshape(pairs*2,6,30,3),torch.zeros(pairs*2,6,2),labels


def main():
    root=Path(__file__).resolve().parent.parent
    out=root/'data/rl_diagnostics/continuous_improvement_v1/d03b_cue_assay'
    out.mkdir(exist_ok=False)
    protocol={'seeds':[7,17],'updates':300,'batch':16,'lr':1e-4,
              'sources':{f:hashlib.sha256((root/f).read_bytes()).hexdigest() for f in
                         ['rl_trader/model.py','rl_trader/config.py','rl_trader/memory_cue_assay.py',
                          'data/rl_diagnostics/continuous_improvement_v1/D03_MEMORY_PLAN.md']}}
    (out/'protocol.json').write_text(json.dumps(protocol,indent=2))
    torch.set_num_threads(2)
    for seed in protocol['seeds']:
        for early in (False,True):
            name=f'{"early" if early else "recent"}_seed{seed}'
            started=time.time();torch.manual_seed(seed)
            model=RecurrentDistributionalQ(3,2,5,AgentConfig())
            optimizer=torch.optim.AdamW(model.parameters(),lr=1e-4)
            generator=torch.Generator().manual_seed(seed+100)
            for step in range(300):
                x,p,y=batch(generator,early)
                q,_=model(x,p)
                loss=torch.nn.functional.cross_entropy(q[:,-1].mean(-1),y)
                assert torch.isfinite(loss)
                optimizer.zero_grad();loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(),10)
                optimizer.step()
                if (step+1)%50==0:
                    print(json.dumps({'run':name,'step':step+1,'loss':loss.item()}),flush=True)
            generator=torch.Generator().manual_seed(seed+10000)
            full=reset=total=0
            model.eval()
            with torch.no_grad():
                for _ in range(16):
                    x,p,y=batch(generator,early)
                    q,_=model(x,p);r,_=model(x[:,-1:],p[:,-1:])
                    full+=(q[:,-1].mean(-1).argmax(-1)==y).sum().item()
                    reset+=(r[:,-1].mean(-1).argmax(-1)==y).sum().item()
                    total+=len(y)
            report={'run':name,'full_accuracy':full/total,'reset_accuracy':reset/total,
                    'examples':total,'updates':300,'seconds':time.time()-started}
            with (out/f'{name}.json').open('x') as f:json.dump(report,f,indent=2)
            print(json.dumps(report),flush=True)
    (out/'COMPLETE').touch(exist_ok=False)


if __name__=='__main__':main()
