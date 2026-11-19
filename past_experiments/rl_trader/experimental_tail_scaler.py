"""Isolated D02 candidate. Not imported by production or current training."""
from dataclasses import dataclass
import json
from pathlib import Path
import numpy as np
from .scaler import FeatureScaler
from .return_tail_diagnostic import soft_tail


@dataclass(frozen=True)
class ReturnTailScaler:
    base: FeatureScaler
    VERSION = 'return-1s-soft-tail-v1'

    @property
    def feature_names(self):
        return self.base.feature_names

    @classmethod
    def fit(cls, trajectories, **kwargs):
        return cls(FeatureScaler.fit(trajectories, **kwargs))

    def transform(self, values):
        values=np.asarray(values)
        if not np.all(np.isfinite(values)):
            raise ValueError('Nonfinite features are not valid scaler inputs')
        result=self.base.transform(values)
        i=self.feature_names.index('return_1s')
        z=(values[...,i].astype(np.float32)-self.base.median[i])/self.base.scale[i]
        mask=np.abs(z)>self.base.clip
        # Preserve existing float32 normalization exactly inside the boundary.
        result[...,i]=np.where(mask,soft_tail(z,self.base.clip).astype(np.float32),result[...,i])
        if not np.all(np.isfinite(result)):
            raise ValueError('Invalid normalized values')
        return result

    def save(self,path):
        path=Path(path)
        # Separate metadata key deliberately makes the legacy loader fail closed.
        with path.open('xb') as f:
            np.savez_compressed(f,tail_scaler_metadata=np.asarray(json.dumps(dict(
                version=self.VERSION,feature_names=self.feature_names,clip=self.base.clip))),
                median=self.base.median,scale=self.base.scale)

    @classmethod
    def load(cls,path):
        with np.load(path,allow_pickle=False) as d:
            if 'tail_scaler_metadata' not in d:
                raise ValueError('Not an explicitly versioned return-tail scaler')
            m=json.loads(str(d['tail_scaler_metadata']))
            if m['version']!=cls.VERSION:
                raise ValueError('Unsupported return-tail transform version')
            base=FeatureScaler(tuple(m['feature_names']),d['median'].copy(),d['scale'].copy(),float(m['clip']))
            if 'return_1s' not in base.feature_names or not np.all(np.isfinite(base.scale)) or np.any(base.scale<=0):
                raise ValueError('Invalid return-tail scaler schema')
            return cls(base)
