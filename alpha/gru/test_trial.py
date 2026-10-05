"""Tiny synthetic-only training tests. Never opens Emerald or real FX data."""
from dataclasses import replace
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import torch
from .archive import ordered_transactions,select_one,CoinSource
from .features import Swap
from .model import AlphaGRU
from .trial import TrialConfig,PriceTape,inspect,chunks,train_and_replay,prepared
from .features import Standardizer
from .run_trial import main,daily_rate


def config(**overrides):
    return TrialConfig(**dict(dict(stale_seconds=60,chunk_seconds=120,max_chunk_swaps=8,
                                  learning_rate=.001,gradient_clip=1.,seed=7),**overrides))


def synthetic():
    for i in range(14):
        yield [Swap(f's{i}',i,0,0,100+i*60,True,1.,1./(1+i*.02),30.,1_000_000_000)]


class TrialTests(unittest.TestCase):
    def test_projected_archive_page_supported(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'archive'
            path.touch()
            source=CoinSource('2026-08-04',{'migrated_epoch':100},
                              [dict(id=1,start_epoch=100,end_epoch_exclusive=200)],{1:[(0,path,0)]})
            header=dict(window_id=1,page_ordinal=0,request_token=None,response_token=None,transactions=1)
            payload=json.dumps(dict(version='helius-swap-decoder-page-v1',transactions=[dict(blockTime=101)])).encode()
            fake=SimpleNamespace(decode_record=lambda f,o:(header,payload,1),
                                 zstandard=SimpleNamespace(ZstdDecompressor=lambda:SimpleNamespace(decompress=lambda b:b)))
            with patch('alpha.gru.archive.helpers',return_value=fake):
                self.assertEqual(list(source.pages()),[[dict(blockTime=101)]])

    def test_archive_adapter_uses_realized_buy_not_requested_budget(self):
        source=CoinSource('2026-08-04',{'mint':'mint','pool':'pool'},[],{})
        event=dict(event='BuyEvent',pool='pool',quote_amount_in=1000*10**9,
                   quote_amount_in_with_lp_fee=2*10**9,lp_fee=10**9,base_amount_out=10**6)
        tx=dict(slot=1,transactionIndex=0,blockTime=100,transaction={'signatures':['sig']},
                meta={'err':None,'postTokenBalances':[{'mint':'mint','uiTokenAmount':{'decimals':6}}]})
        fake=SimpleNamespace(transaction_events=lambda t:[event],transaction_signature=lambda t:'sig',
                             events=lambda t,c,a:[(0,1,1.,1.,30.)])
        with patch('alpha.gru.archive.helpers',return_value=fake),patch.object(source,'pages',return_value=iter([[tx]])):
            result=list(source.transactions())
        self.assertEqual(result[0][0].quote_lamports,10**9)
        self.assertEqual(result[0][0].token_amount,1.)

    def test_future_prices_do_not_enter_features(self):
        def changed():
            for i,tx in enumerate(synthetic()):
                yield tx if i<5 else [replace(tx[0],token_amount=tx[0].token_amount*2)]
        a=list(prepared(synthetic,100,100.,Standardizer()))
        b=list(prepared(changed,100,100.,Standardizer()))
        for i in range(5):
            torch.testing.assert_close(a[i][0],b[i][0])

    def test_labels_deadline_staleness_and_coverage(self):
        tape=PriceTape(1000,1024)
        for t,p in [(100,1.),(350,1.1),(410,.5)]: tape.append(t,p)
        self.assertEqual(tape.target(100,1.,60),(3,'valid'))
        self.assertEqual(tape.target(100,1.,49),(None,'stale'))
        self.assertEqual(tape.target(700,1.,60),(None,'outside_coverage'))
        exact=PriceTape(1000,1024)
        exact.append(400,1.); exact.append(400,1.3)
        self.assertEqual(exact.target(100,1.,0),(4,'valid'))
        with self.assertRaises(MemoryError):
            PriceTape(1000,1).append(1,1.)

    def test_slot_dedup_and_order(self):
        def tx(sig,slot,index): return dict(slot=slot,transactionIndex=index,transaction={'signatures':[sig]})
        a,b,c=tx('a',1,1),tx('b',1,0),tx('c',2,0)
        self.assertEqual(list(ordered_transactions([[a,b],[a,c]])),[b,a,c])
        with self.assertRaises(ValueError): list(ordered_transactions([[c,a]]))
        with self.assertRaises(ValueError): list(ordered_transactions([[a,tx('x',1,1)]]))

    def test_selection_uses_individual_buy_not_total(self):
        class Source:
            def __init__(self,name,amounts): self.coin={'mint':name}; self.amounts=amounts
            def transactions(self):
                yield [Swap(self.coin['mint'],0,0,i,100,True,a,a,10.,int(a*1e9)) for i,a in enumerate(self.amounts)]
        a,b,c=Source('excluded',[1.,100.]),Source('accepted',[60.,60.]),Source('later',[1.])
        selected,skipped=select_one(iter([a,b,c]))
        self.assertIs(selected,b)
        self.assertEqual(len(skipped),1)

    def test_internal_events_masked_and_time_chunks(self):
        def factory():
            for swaps in synthetic():
                first=swaps[0]
                yield [first,replace(first,event_index=1)]
        cfg=config(max_chunk_swaps=3)
        tape,audit=inspect(factory,100,100.,941,cfg)
        blocks=list(chunks(factory,100,100.,tape,cfg))
        self.assertEqual(sum(len(y) for _,y,_ in blocks),28)
        self.assertTrue(all(len(y)<=3 for _,y,_ in blocks))
        self.assertTrue(all(y[0].item()==-100 for _,y,_ in blocks))
        self.assertEqual(sum((y!=-100).sum().item() for _,y,_ in blocks),audit['labels'])
        # Future labels are deliberately not among the nine input channels.
        self.assertTrue(all(x.shape[-1]==9 for x,_,_ in blocks))

    def test_end_to_end_synthetic_training_and_frozen_replay(self):
        cfg=config()
        tape,audit=inspect(synthetic,100,100.,941,cfg)
        torch.manual_seed(cfg.seed)
        model=AlphaGRU()
        original={k:v.clone() for k,v in model.state_dict().items()}
        report=train_and_replay(model,synthetic,100,100.,tape,audit,cfg)
        self.assertGreater(report['updates'],0)
        self.assertTrue(any(not torch.equal(v,original[k]) for k,v in model.state_dict().items()))
        self.assertFalse(model.training)
        for section in ('before_frozen','during_training','after_frozen_in_sample'):
            self.assertEqual(report[section]['labels'],audit['labels'])
            self.assertIsNotNone(report[section]['cross_entropy'])

    def test_invalid_input_halts_inspection(self):
        def bad():
            yield [replace(next(synthetic())[0],quote_reserve_after=None)]
        with self.assertRaises(ValueError): inspect(bad,100,100.,941,config())
        with self.assertRaises(ValueError): config(chunk_seconds=0)
        with self.assertRaises(ValueError): config(stale_seconds=None)

    def test_config_only_never_reads_corpus_or_trains(self):
        with tempfile.TemporaryDirectory(prefix='alpha-config-test-') as directory:
            p=Path(directory)/'config.json'
            p.write_text(json.dumps(vars(config())))
            with patch('alpha.gru.archive.earliest_candidates',side_effect=AssertionError('corpus accessed')):
                with patch('alpha.gru.run_trial.train_and_replay',side_effect=AssertionError('training started')):
                    with contextlib.redirect_stdout(io.StringIO()) as out:
                        main(['--config',str(p)])
            self.assertIn('configuration_validated_only',out.getvalue())

    def test_future_fx_rejected(self):
        with tempfile.TemporaryDirectory(prefix='alpha-fx-test-') as directory:
            p=Path(directory)/'fx.json'
            p.write_text(json.dumps(dict(day='2026-08-04',quote_asset='SOL',source='synthetic',
                                        available_at_epoch=9999999999,usd_per_quote=100)))
            with self.assertRaises(ValueError): daily_rate(p,'2026-08-04')


if __name__=='__main__': unittest.main()
