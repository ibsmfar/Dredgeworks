import numpy as np

def multipliers(outcome, worst):
    outcome=np.asarray(outcome);worst=np.asarray(worst,float)
    if len(outcome)!=len(worst):raise ValueError('Length mismatch')
    stop=outcome==-1
    if not np.isfinite(worst[stop]).all() or np.any(worst[stop]>-.1+1e-6):
        raise ValueError('Missing or invalid stop severity')
    x=np.maximum(1.,-worst[stop]/.1)
    result=np.ones(len(outcome),float);result[stop]=1+x*np.log(x)
    return result

def base_weights(ids,kinds):
    ids=np.asarray(ids);kinds=np.asarray(kinds);n=int(ids.max())+1
    counts=[np.bincount(ids[kinds==k],minlength=n) for k in (0,1)]
    both=(counts[0]>0)&(counts[1]>0);w=np.zeros(len(ids),float)
    for k in (0,1):
        m=kinds==k;w[m]=np.where(both[ids[m]],.8 if k==0 else .2,1.)/counts[k][ids[m]]
    return w

def training_weights(ids,kinds,severity,renormalize):
    base=base_weights(ids,kinds);w=base*np.asarray(severity)
    if not np.isfinite(w).all() or np.any(w<=0):raise ValueError('Invalid weights')
    if renormalize:
        for k in (0,1):
            m=kinds==k;actual=np.bincount(ids[m],weights=w[m]);target=np.bincount(ids[m],weights=base[m],minlength=len(actual))
            w[m]*=target[ids[m]]/actual[ids[m]]
    return w*len(w)/w.sum()

def window_worst(age,price,cross,seconds=4):
    """Inclusive crossing through timestamp +seconds; no rows preceding crossing."""
    end=int(np.searchsorted(age,age[cross]+seconds,side='right'))
    return float(np.min(price[cross:end]))
