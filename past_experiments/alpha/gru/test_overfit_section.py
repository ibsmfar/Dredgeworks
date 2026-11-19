import unittest
from types import SimpleNamespace
import torch
from .features import Swap
from .model import AlphaGRU
from .overfit_section import mixed_section,context,prefix


class SectionTests(unittest.TestCase):
    def test_ten_minute_prefix_has_no_swap_cap(self):
        def source():
            for i in range(1202):
                yield [Swap(str(i),i,0,0,100+i//2,True,1.,2.,30.,10**9)]
        tape=SimpleNamespace(target=lambda t,p,s:(3,'valid'))
        x,y,times=prefix(source,100,73.63,tape,SimpleNamespace(stale_seconds=60),seconds=600,max_swaps=None)
        self.assertEqual(x.shape,(1,1200,9))
        self.assertEqual(len(y),1200)
        self.assertEqual((times[0],times[-1]),(100,699))

    def test_mixed_section_is_contiguous_with_exact_warmup(self):
        def source():
            for i in range(200):
                yield [Swap(str(i),i,0,0,100+i,True,1.,2.,30.,10**9)]
        tape=SimpleNamespace(target=lambda t,p,s:(4 if t<200 else 3,'valid'))
        x,y,times,warm=mixed_section(source,100,73.63,tape,SimpleNamespace(stale_seconds=60))
        self.assertEqual(x.shape,(1,128,9))
        self.assertEqual(warm.shape,(1,36,9))
        self.assertEqual(times,list(range(136,264)))
        self.assertEqual(torch.bincount(y,minlength=5).tolist(),[0,0,0,64,64])
        model=AlphaGRU().eval()
        with torch.no_grad():
            split,_,_=model(x,context(model,warm))
            full,_,_=model(torch.cat([warm,x],dim=1))
        torch.testing.assert_close(split,full[:,36:])


if __name__=='__main__':
    unittest.main()
