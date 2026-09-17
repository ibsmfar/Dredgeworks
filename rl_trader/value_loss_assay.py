"""Exact minimizer of expected production quantile-Huber terminal loss."""
import hashlib
import json
from pathlib import Path
import numpy as np
import torch
from .trainer import quantile_huber_loss


CASES={'flat':([0.],[1.]),'certain_gain':([.03],[1.]),'symmetric':([-.1,.1],[.5,.5]),
       'rare_crash':([.05,-4.],[.98,.02]),'rare_runner':([-.05,2.],[.95,.05]),
       'mirror_crash':([-.05,4.],[.98,.02]),'mirror_runner':([.05,-2.],[.95,.05])}


def solve(values,probabilities,kappa=1.):
    y=np.array(values);p=np.array(probabilities);tau=(np.arange(51)+.5)/51
    lo=np.full(51,y.min()-kappa);hi=np.full(51,y.max()+kappa)
    for _ in range(80):
        q=(lo+hi)/2;delta=y[None,:]-q[:,None]
        grad=-(np.abs(tau[:,None]-(delta<0))*np.clip(delta,-kappa,kappa)*p).sum(1)/kappa
        hi=np.where(grad>0,q,hi);lo=np.where(grad<=0,q,lo)
    q=(lo+hi)/2
    pred=torch.tensor(q,dtype=torch.float64,requires_grad=True)
    target=torch.tensor(y,dtype=torch.float64)[:,None,None].expand(-1,1,51)
    losses=quantile_huber_loss(pred[None,None,:].expand(len(y),1,-1),target,kappa)
    loss=(losses[:,0]*torch.tensor(p)).sum();loss.backward()
    assert pred.grad.abs().max().item()<1e-9
    order=np.argsort(y);ideal=y[order][np.searchsorted(np.cumsum(p[order]),tau)]
    return {'expected_log':float(y@p),'fitted_mean':float(q.mean()),'ideal_quantile_mean':float(ideal.mean()),
            'maximum_stationarity_gradient':pred.grad.abs().max().item(),'quantiles':q.tolist()}


def main():
    torch.set_num_threads(1)
    root=Path(__file__).resolve().parent.parent
    out=root/'data/rl_diagnostics/continuous_improvement_v1/d08_value_loss'
    out.mkdir(exist_ok=False)
    files=[Path(__file__),root/'rl_trader/trainer.py',out.parent/'D08_LOSS_PLAN.md']
    hashes={str(f):hashlib.sha256(f.read_bytes()).hexdigest() for f in files}
    with (out/'protocol.json').open('x') as f:json.dump({'hashes':hashes,'cases':CASES,'kappa':1.,'iterations':80},f)
    report={name:solve(*args) for name,args in CASES.items()}
    with (out/'REPORT.json').open('x') as f:json.dump(report,f,indent=2)
    print(json.dumps({k:{a:b for a,b in v.items() if a!='quantiles'} for k,v in report.items()},indent=2))


if __name__=='__main__':main()
