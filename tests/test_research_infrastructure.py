"""Shared research plumbing: synthetic histories and temporary local inputs only."""

import ast
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import pickle
import sqlite3
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from core.decoding.records import Swap
from core.decoding.quotes import WSOL_MINT
from core.decoding.swaps import events
from core.prices.daily import daily_rate, reference
from core.readers.coins import CoinSource
from core.readers.cohorts import candidates

ROOT = Path(__file__).resolve().parents[1]
HAS_TORCH = importlib.util.find_spec("torch") is not None
DAY = "2026-08-04"


def original(path, names, scope):
    """Load only selected pure definitions from the pinned migration baseline."""
    record = json.loads((ROOT / "docs/shared_components/migration.json").read_text())[
        "research_infrastructure"
    ]
    text = subprocess.check_output(
        ["git", "show", f"{record['baseline_commit']}:{path}"], cwd=ROOT, text=True
    )
    nodes = [
        n
        for n in ast.parse(text).body
        if isinstance(n, (ast.ClassDef, ast.FunctionDef)) and n.name in names
    ]
    assert len(nodes) == len(names)
    name = "_original_shared_" + str(len(sys.modules))
    module = types.ModuleType(name)
    module.__dict__.update(scope)
    sys.modules[name] = module
    exec(
        compile(ast.Module(body=nodes, type_ignores=[]), path, "exec"), module.__dict__
    )
    return module


def fixture_transaction():
    coin = dict(mint="mint", pool="pool", quote_mint=WSOL_MINT)

    def balance(mint, amount, decimals):
        return dict(
            mint=mint,
            owner="pool",
            uiTokenAmount=dict(
                amount=str(amount),
                decimals=decimals,
                uiAmountString=str(amount / 10**decimals),
            ),
        )

    event = dict(
        event="BuyEvent",
        pool="pool",
        base_amount_out=2_000_000,
        quote_amount_in=99_000_000_000,
        quote_amount_in_with_lp_fee=1_010_000_000,
        lp_fee=10_000_000,
        pool_quote_token_reserves=3_000_000_000,
    )
    transaction = dict(
        slot=1,
        transactionIndex=0,
        blockTime=101,
        transaction={"signatures": ["sig"]},
        meta=dict(
            err=None,
            preTokenBalances=[
                balance("mint", 10_000_000, 6),
                balance(WSOL_MINT, 3_000_000_000, 9),
            ],
            postTokenBalances=[
                balance("mint", 8_000_000, 6),
                balance(WSOL_MINT, 4_010_000_000, 9),
            ],
        ),
    )
    return coin, event, transaction


class SharedReaderAndPriceTests(unittest.TestCase):
    def test_reader_and_price_imports_do_not_load_experiments_models_or_read_files(
        self,
    ):
        script = f"""import sys
sys.path.insert(0,{str(ROOT)!r})
from unittest.mock import patch
from pathlib import Path
with patch.object(Path,'open',side_effect=AssertionError('unexpected file access')), patch.object(Path,'exists',side_effect=AssertionError('unexpected path probe')):
    from core.readers import coins, cohorts, corpus
    from core.decoding import records, swaps, transfers
    from core.prices import daily
assert not any(n.startswith(('alpha','zeta','rl_trader','ml_pipeline','torch','numpy','lightgbm','sklearn')) for n in sys.modules)
"""
        subprocess.run([sys.executable, "-I", "-c", script], cwd="/tmp", check=True)

    def test_swap_conversion_and_coin_adapter_preserve_realized_amount(self):
        coin, event, tx = fixture_transaction()
        audit = Counter()
        decoder = lambda _: [event]
        result = events(tx, coin, audit, decoder=decoder)
        self.assertEqual(result, [(0, 1, 1.0, 0.5, 4.01)])
        helper = types.SimpleNamespace(
            transaction_events=decoder,
            events=lambda t, c, a: events(t, c, a, decoder=decoder),
            transaction_signature=lambda t: "sig",
        )
        source = CoinSource(DAY, coin, [], {})
        with (
            patch("core.readers.coins.helpers", return_value=helper),
            patch.object(source, "pages", return_value=iter([[tx]])),
        ):
            converted = list(source.transactions())
        self.assertEqual(
            converted,
            [[Swap("sig", 1, 0, 0, 101, True, 1.0, 2.0, 4.01, 1_000_000_000)]],
        )
        from core.readers.transactions import ordered_transactions, iter_window_pages
        from core.decoding.transfers import direct_base_donation

        old = original(
            "alpha/gru/archive.py",
            {"CoinSource"},
            dict(
                Counter=Counter,
                dataclass=dataclass,
                field=field,
                json=json,
                Swap=Swap,
                ordered_transactions=ordered_transactions,
                iter_window_pages=iter_window_pages,
                direct_base_donation=direct_base_donation,
                helpers=lambda: helper,
            ),
        )
        old_source = old.CoinSource(DAY, coin, [], {})
        with patch.object(old_source, "pages", return_value=iter([[tx]])):
            self.assertEqual(list(old_source.transactions()), converted)

    def test_daily_reference_excludes_future_and_forward_filled_candles(self):
        start = int(
            datetime.fromisoformat(DAY)
            .replace(tzinfo=ZoneInfo("America/Toronto"))
            .timestamp()
        )
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "data/ml_model/daily/reference"
            folder.mkdir(parents=True)
            payload = dict(
                source="coinbase_exchange_public_candles",
                granularity_seconds=60,
                candles=[
                    dict(start_epoch=start - 180, close_usd=100.0),
                    dict(start_epoch=start - 60, close_usd=200.0, forward_filled=True),
                    dict(start_epoch=start, close_usd=300.0),
                ],
            )
            path = folder / f"sol_usd_{DAY}_context6h.json"
            path.write_text(json.dumps(payload))
            out = root / "out"
            out.mkdir()
            rate, info = reference(DAY, out, root=root)
            self.assertEqual(rate, 100.0)
            self.assertEqual(info["available_at_epoch"], start - 120)
            self.assertEqual(
                info["source_sha256"], hashlib.sha256(path.read_bytes()).hexdigest()
            )
            self.assertEqual(daily_rate(out / f"fx_{DAY}.json", DAY), (rate, info))
            from core.util.research_io import write_plain

            old_rate = original(
                "alpha/gru/run_trial.py",
                {"daily_rate"},
                dict(json=json, datetime=datetime, ZoneInfo=ZoneInfo),
            )
            old_reference = original(
                "alpha/gru/cohort_preflight.py",
                {"reference"},
                dict(
                    json=json,
                    datetime=datetime,
                    ZoneInfo=ZoneInfo,
                    hashlib=hashlib,
                    write=write_plain,
                    daily_rate=old_rate.daily_rate,
                    helpers=lambda: types.SimpleNamespace(ROOT=root),
                ),
            )
            expected_bytes = (out / f"fx_{DAY}.json").read_bytes()
            self.assertEqual(old_reference.reference(DAY, out), (rate, info))
            self.assertEqual((out / f"fx_{DAY}.json").read_bytes(), expected_bytes)

            info["available_at_epoch"] = start + 1
            (out / "future.json").write_text(json.dumps(info))
            with self.assertRaisesRegex(ValueError, "available by graduation"):
                daily_rate(out / "future.json", DAY)

    def test_cohort_loader_preserves_existing_order_without_selecting_a_split(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            control = root / "acquisition_sprint_20260907/continuous_first12h"
            control.mkdir(parents=True)
            (control / "parts.json").write_text(
                json.dumps(
                    dict(parts=[dict(cohort_local_date=DAY, policy_version="policy")])
                )
            )
            directory = root / "data/ml_universe"
            directory.mkdir(parents=True)
            db = sqlite3.connect(directory / "universe.sqlite")
            db.executescript("""CREATE TABLE graduated_mints(mint,pool,quote_mint,migrated_epoch,migrated_slot);
CREATE TABLE enrichment_windows(id,mint,policy_version,start_epoch,end_epoch_exclusive);
INSERT INTO graduated_mints VALUES('later','pool2','quote',200,2),('first','pool1','quote',100,1);
INSERT INTO enrichment_windows VALUES(3,'later','policy',200,300),(2,'first','policy',150,200),(1,'first','policy',100,150);""")
            db.close()
            result = candidates(DAY, root=root)
            self.assertEqual(
                [[r["id"] for r in group] for group in result], [[1, 2], [3]]
            )
            old = original(
                "alpha/gru/cohort_preflight.py",
                {"candidates"},
                dict(
                    json=json,
                    sqlite3=sqlite3,
                    helpers=lambda: types.SimpleNamespace(ROOT=root),
                ),
            )
            self.assertEqual(old.candidates(DAY), result)

            with self.assertRaisesRegex(ValueError, "No cohort"):
                candidates("2026-08-05", root=root)

    def test_shared_core_and_unlocked_zeta_do_not_import_old_experiments(self):
        excluded = ROOT / "zeta/research/downside_v3/run.py"
        for folder in (ROOT / "core", ROOT / "zeta/research"):
            for path in folder.rglob("*.py"):
                if path == excluded or "__pycache__" in path.parts:
                    continue
                for node in ast.walk(ast.parse(path.read_text())):
                    names = (
                        [node.module]
                        if isinstance(node, ast.ImportFrom) and node.module
                        else [item.name for item in node.names]
                        if isinstance(node, ast.Import)
                        else []
                    )
                    for name in names:
                        self.assertFalse(
                            name.split(".")[0]
                            in {"alpha", "ml_lab", "rl_trader", "past_experiments"},
                            (path, node.lineno, name),
                        )

    def test_original_swap_conversion_matches_new_converter(self):
        from core.decoding.quotes import normalize_quote_mint
        from decimal import Decimal

        coin, event, tx = fixture_transaction()
        decoder = lambda _: [event]
        old = original(
            "alpha/summarize_first10.py",
            {"events"},
            dict(
                Decimal=Decimal,
                normalize_quote_mint=normalize_quote_mint,
                WSOL_MINT=WSOL_MINT,
                transaction_events=decoder,
            ),
        )
        left, right = Counter(), Counter()
        self.assertEqual(
            old.events(tx, coin, left), events(tx, coin, right, decoder=decoder)
        )
        self.assertEqual(left, right)
        failed = dict(tx, meta=dict(tx["meta"], err="failed"))
        self.assertEqual(
            old.events(failed, coin, Counter()),
            events(failed, coin, Counter(), decoder=decoder),
        )


@unittest.skipUnless(
    HAS_TORCH, "Torch is needed for tensor-preparation parity; use the RL environment"
)
class SharedTensorPreparationTests(unittest.TestCase):
    def test_features_and_quiet_histories_match_original_arrays_labels_weights_and_digests(
        self,
    ):
        import torch
        from core.ml import (
            tracked_features,
            quiet_features,
            input_contract,
            return_labels,
        )

        old_features = original(
            "alpha/gru/features.py",
            {
                "Swap",
                "TrackedContext",
                "is_zero_output_sell",
                "transform",
                "Standardizer",
            },
            dict(
                dataclass=dataclass,
                math=math,
                torch=torch,
                FEATURES=input_contract.FEATURES,
            ),
        )
        old_labels = original(
            "alpha/gru/model.py",
            {"return_bucket"},
            dict(BUCKET_BOUNDARIES=return_labels.BUCKET_BOUNDARIES),
        )
        from bisect import bisect_right

        old_quiet = original(
            "alpha/gru/quiet.py",
            {"Context", "events", "group_shares", "weights", "Coin", "prepare"},
            dict(
                bisect_right=bisect_right,
                asdict=asdict,
                dataclass=dataclass,
                hashlib=hashlib,
                math=math,
                torch=torch,
                TrackedContext=old_features.TrackedContext,
                transform=old_features.transform,
                is_zero_output_sell=old_features.is_zero_output_sell,
                return_bucket=old_labels.return_bucket,
            ),
        )
        for fx in (1.0, 150.0):
            history = []
            for i, stamp in enumerate((100, 100, 160, 220, 400, 400, 900, 1300)):
                q = 0.0 if i == 4 else 1.0 + i * 0.25
                history.append(
                    [
                        Swap(
                            str(i),
                            i + 1,
                            0,
                            0,
                            stamp,
                            i != 4,
                            q,
                            1.0 + i * 0.1,
                            30.0 + i,
                            int(q * 1e9),
                        )
                    ]
                )
            factory = lambda: iter(history)
            a = old_quiet.prepare(factory, "mint", 100, 1800, fx)
            b = quiet_features.prepare(factory, "mint", 100, 1800, fx)
            for key in ("x", "y", "kinds", "w"):
                self.assertTrue(torch.equal(getattr(a, key), getattr(b, key)), key)
            self.assertEqual(a.cuts, b.cuts)
            self.assertEqual(a.audit, b.audit)
            torch.testing.assert_close(
                tracked_features.transform(
                    old_features.TrackedContext(100, fx).update(history[0][0])
                ),
                old_features.transform(
                    old_features.TrackedContext(100, fx).update(history[0][0])
                ),
                rtol=0,
                atol=0,
            )
            with self.assertRaisesRegex(ValueError, "Source differs"):
                quiet_features.prepare(
                    factory,
                    "mint",
                    100,
                    1800,
                    fx,
                    dict(digest="wrong", swaps=8, transactions=8),
                )
        self.assertFalse(hasattr(quiet_features, "Forecast"))
        self.assertFalse(hasattr(quiet_features, "train_coin"))

    def test_preparation_matches_preserved_execution_feature_fixture(self):
        import numpy as np
        from core.ml.quiet_features import events as prepared_events
        from core.ml.window_features import extras, context

        fixture = ROOT / "zeta/execution/tests/fixtures"
        data = json.loads((fixture / "features.json").read_text())
        txs = []
        for i, (rows, t) in enumerate(zip(data["transactions"], data["times"])):
            txs.append(
                [
                    Swap(
                        str(i),
                        i,
                        0,
                        j,
                        t,
                        row["buy"],
                        row["quote_amount"],
                        row["token_amount"],
                        row["quote_reserve_after"],
                        int(row["quote_amount"] * 1e9),
                    )
                    for j, row in enumerate(rows)
                ]
            )
        xs = []
        ts = []
        ends = []
        size = []
        begin = []
        net = []
        indices = []
        for x, stamp, price, kind, real, digest in prepared_events(
            lambda: iter(txs), data["graduation"], data["fx"], data["times"][-1] + 1
        ):
            n = len(x)
            start = len(ts)
            xs.extend(x.numpy())
            ts.extend([stamp - data["graduation"]] * n)
            ends.extend([False] * n)
            size.extend([0.0] * n)
            net.extend([0.0] * n)
            begin.extend(range(start, start + n))
            if real:
                tx = txs[len(indices)]
                ends[-1] = True
                size[-1] = sum(row.quote_amount * data["fx"] for row in tx)
                net[-1] = sum(
                    row.quote_amount * data["fx"] * (1 if row.buy else -1) for row in tx
                )
                begin[-1] = start
                indices.append(len(ts) - 1)
        x = np.array(xs)
        ts = np.array(ts)
        ends = np.array(ends)
        size = np.array(size)
        begin = np.array(begin)
        net = np.array(net)
        idx = np.arange(len(x))
        full = np.concatenate(
            [x, extras(x, ts, ends), context(x, ts, ends, size, begin)], axis=1
        )
        z = full[:, :25].astype(float).copy()
        z[:, 0] = np.sign(net) * np.log1p(abs(net))
        before = np.maximum(begin - 1, 0)
        z[ends, 2] = x[ends, 7] - x[before[ends], 7]
        prev = np.r_[-1, np.maximum.accumulate(np.where(ends, idx, -1))[:-1]]
        z[ends & (prev < 0), 2] = 0
        gap = np.where(prev >= 0, ts - ts[np.maximum(prev, 0)], 0)
        z[ends, 3] = np.log1p(gap[ends])
        actual = z[indices][:, [j for j in range(25) if j != 1]].astype(np.float32)
        expected = np.load(fixture / "expected.npy")
        np.testing.assert_array_equal(actual, expected)

    def test_legacy_class_and_preparation_interfaces_remain_available(self):
        from core.ml import quiet_features, tracked_features
        import alpha.gru.features as legacy_features
        from alpha.gru import quiet as legacy_quiet

        self.assertIs(legacy_features, tracked_features)
        self.assertIs(legacy_features.Swap, Swap)
        self.assertIs(legacy_quiet.prepare, quiet_features.prepare)
        self.assertIs(legacy_quiet.Coin, quiet_features.Coin)
        self.assertIs(pickle.loads(b"calpha.gru.features\nSwap\n."), Swap)
        self.assertIs(pickle.loads(b"calpha.gru.quiet\nCoin\n."), quiet_features.Coin)


if __name__ == "__main__":
    unittest.main()
