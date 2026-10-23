import unittest,json,sys
from pathlib import Path
import numpy as np
from zeta.execution.features import Features,Swap
from zeta.execution.model import Model
from zeta.execution.config import HOME

class FeatureTests(unittest.TestCase):
 def test_reference_parity(self):
  p=Path(__file__).parent/'fixtures';d=json.loads((p/'features.json').read_text());f=Features(d['graduation'],d['fx'])
  x=np.array([f.update(t,(i,0),[Swap(**s) for s in tx])[0] for i,(t,tx) in enumerate(zip(d['times'],d['transactions']))])
  np.testing.assert_allclose(x,np.load(p/'expected.npy'),rtol=2e-6,atol=2e-6,equal_nan=True)
  m=Model();a=m.booster.predict(x,num_threads=1);b=m.booster.predict(np.load(p/'expected.npy'),num_threads=1)
  np.testing.assert_allclose(a,b,rtol=0,atol=1e-12)
  self.assertNotIn('torch',sys.modules)
 def test_frozen_prediction_fixture(self):
  m=Model();f=np.load(HOME/'frozen/zeta_20261004_v1/prediction_fixture.npz')
  p=m.booster.predict(f['x'],num_threads=1)
  np.testing.assert_allclose(p,f['probability'],rtol=0,atol=1e-12)
  np.testing.assert_array_equal(p>=m.cutoff,f['call'])
