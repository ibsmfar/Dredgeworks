from pathlib import Path
import tempfile
import unittest
import numpy as np
from rl_trader.scaler import FeatureScaler
from rl_trader.experimental_tail_scaler import ReturnTailScaler


class TailScalerTests(unittest.TestCase):
    def setUp(self):
        self.base=FeatureScaler(('a','return_1s','c'),np.zeros(3,dtype=np.float32),np.array([1,.001,1],dtype=np.float32))
        self.scaler=ReturnTailScaler(self.base)
        self.values=np.array([[1,0,100],[2,.001,-100],[3,.05,0],[4,.5,3]],dtype=np.float32)

    def test_only_extreme_return_changes(self):
        old=self.base.transform(self.values)
        new=self.scaler.transform(self.values)
        np.testing.assert_array_equal(old[:,[0,2]],new[:,[0,2]])
        np.testing.assert_array_equal(old[:2,1],new[:2,1])
        self.assertGreater(new[3,1],new[2,1])
        np.testing.assert_array_equal(new,np.stack([self.scaler.transform(x) for x in self.values]))

    def test_roundtrip_and_fail_closed(self):
        with tempfile.TemporaryDirectory(prefix='rl-tail-test-') as folder:
            path=Path(folder)/'tail.npz'
            self.scaler.save(path)
            loaded=ReturnTailScaler.load(path)
            np.testing.assert_array_equal(loaded.transform(self.values),self.scaler.transform(self.values))
            with self.assertRaises(KeyError): FeatureScaler.load(path)
            with self.assertRaises(FileExistsError): self.scaler.save(path)
            legacy=Path(folder)/'legacy.npz'
            self.base.save(legacy)
            with self.assertRaises(ValueError): ReturnTailScaler.load(legacy)

    def test_nonfinite_rejected(self):
        for value in [float('nan'),float('inf')]:
            with self.assertRaises(ValueError): self.scaler.transform(np.array([0,value,0]))

    def test_training_batch_and_online_blocks_match(self):
        batch=np.broadcast_to(self.values,(2,3,*self.values.shape)).copy()
        actual=self.scaler.transform(batch)
        for b in range(2):
            for t in range(3):
                np.testing.assert_array_equal(actual[b,t],self.scaler.transform(batch[b,t]))
        np.testing.assert_array_equal(actual[...,[0,2]],self.base.transform(batch)[...,[0,2]])


if __name__=='__main__': unittest.main()
