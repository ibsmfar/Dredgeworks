"""Synthetic forward-only checks. No backward pass, optimizer, or real data."""
from dataclasses import replace
import tempfile
from pathlib import Path
import unittest
import torch
from .features import Swap, TrackedContext, FEATURES, INPUT_SIZE, Standardizer, transform
from .model import AlphaGRU, return_bucket, save_checkpoint, load_checkpoint
from .runtime import CoinSession


def swap(index=0, amount=1.0, **kwargs):
    defaults = dict(signature=f'tx{index}', slot=index+1, transaction_index=0,
                    event_index=0, timestamp=100+index, buy=True, quote_amount=amount,
                    token_amount=amount, quote_lamports=round(amount*1e9), quote_reserve_after=50.0)
    defaults.update(kwargs)
    return Swap(**defaults)


class SetupTests(unittest.TestCase):
    def test_nine_causal_features(self):
        state = TrackedContext(100, 150)
        first = state.update(swap())
        self.assertEqual(first['swap_usd'], 150)
        self.assertEqual(first['price_change'], 0)
        self.assertEqual(first['elapsed_seconds'], 0)
        self.assertEqual(first['return_since_start'], 0)
        self.assertEqual(first['drawdown'], 0)
        self.assertEqual(len(first), 9)
        second = state.update(swap(1, 2, token_amount=1, quote_reserve_after=0))
        self.assertEqual(second['cumulative_usd'], 450)
        self.assertEqual(second['return_since_start'], 1)
        self.assertEqual(second['drawdown'], 0)
        x = transform(second)
        self.assertEqual(x.shape, (9,))
        self.assertEqual(x[4].item(), 0)  # genuine zero reserve stays zero
        self.assertAlmostEqual(x[7].item(), .69314718, places=6)
        last = state.update(swap(2, .5, token_amount=1))
        self.assertEqual(last['drawdown'], -.75)
        with self.assertRaises(ValueError):
            state.update(swap(2))

    def test_zero_trade_price_is_missing(self):
        state = TrackedContext(100, 1)
        state.update(swap())
        r = state.update(swap(1, 0))
        self.assertIsNone(r['return_since_start'])
        self.assertEqual(state.previous_price, 1)

    def test_scaler_train_only_and_complete_inputs(self):
        scaler = Standardizer()
        x = torch.ones(3, len(FEATURES))
        with self.assertRaises(ValueError):
            scaler.fit(x, split='validation')
        scaler.fit(x, split='train')  # synthetic normalization only
        row = TrackedContext(100, 1).update(swap())
        encoded = scaler.encode(row)
        self.assertEqual(encoded.shape, (INPUT_SIZE,))
        self.assertEqual(encoded[-1].item(), 0)
        self.assertEqual(encoded[len(FEATURES)-1].item(), 0)
        self.assertTrue(torch.isfinite(encoded).all())
        with self.assertRaises(ValueError):
            scaler.fit(torch.full_like(x, float('nan')), split='train')
        with self.assertRaises(ValueError):
            scaler.encode(dict(row, quote_reserve_usd=None))
        with self.assertRaises(ValueError):
            scaler.encode(dict(row, initial_cohort_share=.1))

    def test_model_rejects_old_width(self):
        model = AlphaGRU().eval()
        self.assertEqual(model.gru.input_size, 9)
        for width in (11, 18, 22):
            with self.assertRaises(ValueError):
                model(torch.zeros(1, 1, width))

    def test_unresolved_input_does_not_advance_session(self):
        session = CoinSession(AlphaGRU().eval(), 100, 1)
        with self.assertRaises(ValueError):
            session.observe_transaction([swap(quote_reserve_after=None)], complete=True)
        self.assertIsNone(session.hidden)
        self.assertEqual(session.tracked.volume, 0)
        self.assertEqual(session.eligibility, 'pending')
        self.assertIsNotNone(session.observe_transaction([swap()], complete=True))
        hidden = session.hidden.clone()
        with self.assertRaises(ValueError):
            session.observe_transaction([swap(1,0)], complete=True)
        torch.testing.assert_close(session.hidden, hidden)
        self.assertEqual(session.tracked.volume, 1)

    @torch.inference_mode()
    def test_padding_and_stream_equivalence(self):
        torch.manual_seed(1)
        model = AlphaGRU().eval()
        x = torch.randn(2, 4, INPUT_SIZE)
        logits, h, mask = model(x, lengths=[4, 2])
        self.assertEqual(mask.sum().item(), 6)
        single, hs, _ = model(x[1:2, :2])
        torch.testing.assert_close(logits[1, :2], single[0])
        torch.testing.assert_close(h[:, 1:2], hs)
        full, hf, _ = model(x[:1])
        hidden = None
        pieces = []
        for t in range(4):
            out, hidden, _ = model(x[:1, t:t+1], hidden)
            pieces.append(out)
        torch.testing.assert_close(torch.cat(pieces, 1), full)
        torch.testing.assert_close(hidden, hf)

    def test_gate_and_separate_coin_state(self):
        model = AlphaGRU().eval()
        before = {k:v.clone() for k,v in model.state_dict().items()}
        a = CoinSession(model, 100, 100)
        with self.assertRaises(ValueError):
            a.observe_transaction([swap()], complete=False)
        self.assertEqual(a.eligibility, 'pending')
        large = replace(swap(amount=100), event_index=1)
        self.assertIsNone(a.observe_transaction([swap(), large], complete=True))
        self.assertEqual(a.eligibility, 'excluded')
        self.assertIsNone(a.hidden)
        b, c = CoinSession(model,100,100), CoinSession(model,100,100)
        # Two 60 SOL buys do not trigger the INDIVIDUAL-buy gate.
        p = b.observe_transaction([swap(amount=60), replace(swap(amount=60), event_index=1)], complete=True)
        self.assertAlmostEqual(p.sum().item(), 1, places=6)
        self.assertIsNone(c.hidden)
        c.observe_transaction([swap()], complete=True)
        old_volume, old_hidden = c.tracked.volume, c.hidden.clone()
        with self.assertRaises(ValueError):
            c.observe_transaction([swap()], complete=True)  # duplicate
        self.assertEqual(c.tracked.volume, old_volume)
        torch.testing.assert_close(c.hidden, old_hidden)
        for k,v in model.state_dict().items():
            torch.testing.assert_close(v, before[k])

    def test_non_sol_pending(self):
        session = CoinSession(AlphaGRU().eval(),100,1,quote_asset='USDC')
        with self.assertRaises(ValueError):
            session.observe_transaction([swap()], complete=True)
        self.assertEqual(session.eligibility, 'pending')

    def test_buckets_and_checkpoint(self):
        self.assertEqual([return_bucket(v) for v in [-1,-.20,-.05,.05,.20]], [0,1,2,3,4])
        model, scaler = AlphaGRU().eval(), Standardizer()
        with tempfile.TemporaryDirectory(prefix='alpha-gru-test-') as directory:
            path = Path(directory)/'synthetic.pt'
            save_checkpoint(path,model,scaler)
            loaded, restored = load_checkpoint(path)
            self.assertFalse(restored.fitted)
            for k,v in model.state_dict().items():
                torch.testing.assert_close(v,loaded.state_dict()[k])
            old = torch.load(path, weights_only=True)
            old['schema'] = 'alpha-gru-v1'
            torch.save(old,path)
            with self.assertRaises(ValueError):
                load_checkpoint(path)


if __name__ == '__main__':
    unittest.main()
