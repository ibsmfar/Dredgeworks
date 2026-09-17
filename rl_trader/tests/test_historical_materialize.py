import json
import tempfile
import unittest
import zlib
import hashlib
import sqlite3
from dataclasses import asdict
from pathlib import Path

from ml_db import connect
from spool_enrichment_pages import PageMeta
from rl_trader.contracts import SwapEvent
from rl_trader.historical_materialize import (
    BundleTimeline,
    CandidateSeed,
    CoverageLedger,
    HistoricalGateConfig,
    HistoricalRetirementConfig,
    OrderedPoolState,
    OrderedSwap,
    ReferenceBook,
    RawTransactionReader,
    find_activation,
    load_coverage,
    load_mint_swaps_from_database,
    load_mint_raw_swaps_from_database,
    materialize_terminal_campaign,
    archive_window_identity,
    _windows_for_day,
    transaction_order_index,
    validate_transaction_order,
)


def swap(epoch: int, side: str, quote: float, price: float = 0.0002) -> OrderedSwap:
    event = SwapEvent(
        epoch * 1_000, f"sig-{epoch}-{side}", epoch, "mint", "pool", side,
        1_000.0, quote, price, "wallet", 500_000_000.0, 50_000.0,
    )
    return OrderedSwap(event, 0, 500_000_000.0, 50_000.0)


def indexed_swap(
    epoch: int, index: int, side: str, quote: float, price: float
) -> OrderedSwap:
    event = SwapEvent(
        epoch * 1_000, f"sig-{epoch}-{index}", epoch, "mint", "pool", side,
        1_000.0, quote, price, f"wallet-{index}", 500_000_000.0, 50_000.0,
    )
    return OrderedSwap(event, index, 500_000_000.0, 50_000.0)


def token_balance(index: int, mint: str, owner: str, value: str) -> dict:
    return {
        "accountIndex": index,
        "mint": mint,
        "owner": owner,
        "uiTokenAmount": {"uiAmountString": value},
    }


def raw_buy(epoch: int) -> dict:
    wsol = "So11111111111111111111111111111111111111112"
    return {
        "blockTime": epoch,
        "slot": epoch,
        "transactionIndex": 7,
        "transaction": {
            "signatures": [f"raw-{epoch}"],
            "message": {"accountKeys": [
                {"pubkey": "wallet", "signer": True},
                {"pubkey": "pool", "signer": False},
                {"pubkey": "wallet-token", "signer": False},
                {"pubkey": "wallet-sol", "signer": False},
            ]},
        },
        "meta": {
            "err": None,
            "preTokenBalances": [
                token_balance(1, "mint", "pool", "1000"),
                token_balance(2, "mint", "wallet", "0"),
                token_balance(1, wsol, "pool", "10"),
                token_balance(3, wsol, "wallet", "5"),
            ],
            "postTokenBalances": [
                token_balance(1, "mint", "pool", "900"),
                token_balance(2, "mint", "wallet", "100"),
                token_balance(1, wsol, "pool", "11"),
                token_balance(3, wsol, "wallet", "4"),
            ],
        },
    }


class HistoricalMaterializeTests(unittest.TestCase):
    def test_raw_order_restores_legacy_database_default(self):
        self.assertEqual(transaction_order_index({"transactionIndex": 2050}, -1), 2050)
        self.assertEqual(transaction_order_index({}, 7), 7)
        with self.assertRaisesRegex(ValueError, "order conflict"):
            transaction_order_index({"transactionIndex": 8}, 7)

    def test_same_slot_without_verified_order_is_rejected(self):
        from dataclasses import replace
        rows = [indexed_swap(100, 0, "buy", 100, .1), indexed_swap(100, 1, "buy", 200, .2)]
        validate_transaction_order(rows, [])
        with self.assertRaisesRegex(ValueError, "unverified within-slot"):
            validate_transaction_order([replace(rows[0], transaction_index=-1), rows[1]], [])

    def test_archive_identity_survives_revised_graduation_date(self):
        connection = sqlite3.connect(":memory:")
        connection.executescript("""
            CREATE TABLE graduated_mints(mint TEXT,quote_mint TEXT,migrated_epoch INTEGER);
            CREATE TABLE enrichment_windows(id INTEGER,mint TEXT,pool TEXT,policy_version TEXT);
            INSERT INTO graduated_mints VALUES('mint','quote',2000);
            INSERT INTO enrichment_windows VALUES(42,'mint','pool','old-policy');
        """)
        self.assertEqual(_windows_for_day(connection, "old-policy", 0, 1000), {})
        self.assertEqual(archive_window_identity(connection, 42, "old-policy"), ("mint", "pool", "quote"))
        with self.assertRaisesRegex(RuntimeError, "policy mismatch"):
            archive_window_identity(connection, 42, "wrong-policy")
        with self.assertRaisesRegex(RuntimeError, "absent"):
            archive_window_identity(connection, 43, "old-policy")
        connection.close()

    def test_spool_reference_checks_payload_and_transaction_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            page_dir = root / "wanted" / "42"
            page_dir.mkdir(parents=True)
            compressed = zlib.compress(json.dumps({"transactions": [raw_buy(110)]}).encode())
            digest = hashlib.sha256(compressed).hexdigest()
            filename = "00000000.json.zlib"
            (page_dir / filename).write_bytes(compressed)
            meta = PageMeta(42, 0, None, None, 1, 110, 110, 50,
                            len(compressed), digest, filename)
            (page_dir / "00000000.meta.json").write_text(json.dumps(asdict(meta)))
            ref = json.dumps(dict(policy="wanted", window_id=42, page_ordinal=0,
                                  data_file=filename, sha256=digest, transaction_offset=0)).encode()
            reader = RawTransactionReader((root,))
            self.assertEqual(reader.read("spool-page-ref-v1", ref, "raw-110"), raw_buy(110))
            with self.assertRaisesRegex(ValueError, "signature mismatch"):
                reader.read("spool-page-ref-v1", ref, "wrong-signature")
            (page_dir / filename).write_bytes(compressed + b"bad")
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                RawTransactionReader((root,)).read("spool-page-ref-v1", ref, "raw-110")

    def test_raw_database_loader_restores_pool_reserves(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            connection = connect(Path(directory) / "test.sqlite")
            connection.execute(
                "INSERT INTO graduated_mints "
                "(mint,pool,quote_mint,migrated_at_utc,migrated_epoch,source) "
                "VALUES ('mint','pool',?,'1970-01-01T00:00:00Z',100,'test')",
                ("So11111111111111111111111111111111111111112",),
            )
            connection.execute(
                "INSERT INTO enrichment_windows(policy_version,mint,pool,trigger_epoch,"
                "start_epoch,end_epoch_exclusive,decision_eligible_epoch,selection_reason,"
                "estimated_transactions,max_transactions,priority) "
                "VALUES('wanted','mint','pool',100,100,200,100,'test',10,10,1)"
            )
            transaction = raw_buy(110)
            transaction["transactionIndex"] = 7
            raw = json.dumps(transaction).encode()
            blob = zlib.compress(raw)
            connection.execute(
                "INSERT INTO exact_transactions(signature,mint,pool,block_time,slot,"
                "succeeded,raw_codec,raw_bytes,compressed_bytes,raw_blob,transaction_index) "
                "VALUES('raw-110','mint','pool',110,110,1,'zlib-json-v1',?,?,?,-1)",
                (len(raw), len(blob), blob),
            )
            connection.commit()
            reference = type("Reference", (), {"usd": lambda self, epoch: 100.0})()
            rows = load_mint_raw_swaps_from_database(
                connection, "mint", "pool", reference, ("wanted",)
            )
            connection.close()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].transaction_index, 7)
            self.assertEqual(rows[0].token_reserve, 900.0)
            self.assertEqual(rows[0].quote_reserve_usd, 1_100.0)

    def test_database_discovery_loader_is_policy_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            connection = connect(Path(directory) / "test.sqlite")
            connection.execute(
                "INSERT INTO graduated_mints "
                "(mint,pool,migrated_at_utc,migrated_epoch,source,quote_mint) "
                "VALUES ('mint','pool','1970-01-01T00:00:00Z',100,'test',?)",
                ("So11111111111111111111111111111111111111112",),
            )
            connection.execute(
                "INSERT INTO enrichment_windows(policy_version,mint,pool,trigger_epoch,"
                "start_epoch,end_epoch_exclusive,decision_eligible_epoch,selection_reason,"
                "estimated_transactions,max_transactions,priority) "
                "VALUES('wanted','mint','pool',100,100,200,100,'test',10,10,1)"
            )
            for epoch in (99, 110, 210):
                signature = f"sig-{epoch}"
                connection.execute(
                    "INSERT INTO exact_transactions(signature,mint,pool,block_time,slot,"
                    "succeeded,raw_codec,raw_bytes,compressed_bytes,raw_blob,transaction_index) "
                    "VALUES(?,?,?,?,?,1,'test',1,1,X'00',0)",
                    (signature, "mint", "pool", epoch, epoch),
                )
                connection.execute(
                    "INSERT INTO exact_swaps(signature,mint,pool,block_time,slot,side,"
                    "token_amount,quote_mint,quote_amount,execution_price_quote,"
                    "pool_price_quote,trader,decoder_version) VALUES(?,?,?,?,?,'buy',1,?,"
                    "1,0.001,0.001,'wallet','test')",
                    (
                        signature, "mint", "pool", epoch, epoch,
                        "So11111111111111111111111111111111111111112",
                    ),
                )
            connection.commit()
            reference = type("Reference", (), {"usd": lambda self, epoch: 100.0})()
            rows = load_mint_swaps_from_database(
                connection, "mint", "pool", reference, ("wanted",)
            )
            connection.close()
            self.assertEqual([row.epoch for row in rows], [110])
            self.assertEqual(rows[0].event.quote_usd, 100.0)

    def test_partial_activation_second_is_excluded_like_live_collection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            connection = connect(Path(directory) / "test.sqlite")
            connection.execute(
                "INSERT INTO graduated_mints "
                "(mint,pool,migrated_at_utc,migrated_epoch,source) "
                "VALUES ('mint','pool','1970-01-01T00:00:00Z',0,'test')"
            )
            connection.execute(
                "INSERT INTO bundle_fingerprints "
                "(mint,fingerprint_version,creation_signature,creation_slot,"
                "creation_epoch,total_supply,initial_bundled_tokens,"
                "initial_bundled_supply_pct,initial_largest_cluster_pct,"
                "initial_cluster_wallet_count,confidence,bundle_sequence_complete,"
                "accounts_truncated,raw_summary_json) "
                "VALUES ('mint','test','create',1,0,1000000000,0,0,0,0,1,1,0,'{}')"
            )
            connection.commit()
            rows = [
                indexed_swap(100, index, "buy", 1_000.0, 0.0002)
                for index in range(10)
            ]
            rows.append(indexed_swap(100, 10, "sell", 100.0, 0.0003))
            trajectory, status = materialize_terminal_campaign(
                CandidateSeed("mint", "pool", 0, 100),
                rows,
                CoverageLedger([(-300, 1_000)], []),
                connection,
                horizon_end_epoch=104,
                retirement_config=HistoricalRetirementConfig(
                    seconds_without_meaningful_volume=2,
                    absolute_volume_usd=1_000_000.0,
                ),
            )
            connection.close()
            self.assertEqual(status["status"], "terminal")
            assert trajectory is not None
            self.assertAlmostEqual(trajectory.mark_prices_usd[0], 0.0003)
            self.assertEqual(float(trajectory.features[0][trajectory.feature_names.index("w5_log_sell_usd")]), 0.0)

    def test_liquidity_drain_sets_zero_value_without_fake_sell_flow(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            connection = connect(Path(directory) / "test.sqlite")
            connection.execute(
                "INSERT INTO graduated_mints "
                "(mint,pool,migrated_at_utc,migrated_epoch,source) "
                "VALUES ('mint','pool','1970-01-01T00:00:00Z',0,'test')"
            )
            connection.execute(
                "INSERT INTO bundle_fingerprints "
                "(mint,fingerprint_version,creation_signature,creation_slot,"
                "creation_epoch,total_supply,initial_bundled_tokens,"
                "initial_bundled_supply_pct,initial_largest_cluster_pct,"
                "initial_cluster_wallet_count,confidence,bundle_sequence_complete,"
                "accounts_truncated,raw_summary_json) "
                "VALUES ('mint','test','create',1,0,1000000000,0,0,0,0,1,1,0,'{}')"
            )
            connection.commit()
            rows = [
                indexed_swap(100, index, "buy", 1_000.0, 0.0002)
                for index in range(10)
            ]
            drain = OrderedPoolState("drain", 101_000, 101, 0, 0.0, 0.0)
            trajectory, status = materialize_terminal_campaign(
                CandidateSeed("mint", "pool", 0, 100),
                rows,
                CoverageLedger([(-300, 1_000)], []),
                connection,
                horizon_end_epoch=110,
                retirement_config=HistoricalRetirementConfig(
                    seconds_below_floor=2,
                    seconds_without_meaningful_volume=99,
                ),
                pool_states=[drain],
            )
            self.assertEqual(status["retirement_reason"], "five_minutes_below_70k")
            assert trajectory is not None
            self.assertEqual(list(trajectory.mark_prices_usd), [0.0, 0.0])
            self.assertFalse(trajectory.executable_buy.any())
            self.assertFalse(trajectory.executable_sell.any())
            self.assertEqual(float(trajectory.features[0][4]), -1.0)
            # A drain in the trigger second must carry into the first frame.
            same_second_drain = OrderedPoolState("drain", 100_000, 100, 11, 0.0, 0.0)
            trajectory, status = materialize_terminal_campaign(
                CandidateSeed("mint", "pool", 0, 100), rows,
                CoverageLedger([(-300, 103)], []), connection,
                horizon_end_epoch=110,
                retirement_config=HistoricalRetirementConfig(seconds_below_floor=2),
                pool_states=[same_second_drain],
            )
            self.assertEqual(status["status"], "terminal")
            self.assertEqual(list(trajectory.mark_prices_usd), [0.0, 0.0])
            # The same gap before retirement must reject the whole trajectory.
            trajectory, status = materialize_terminal_campaign(
                CandidateSeed("mint", "pool", 0, 100), rows,
                CoverageLedger([(-300, 102)], []), connection,
                horizon_end_epoch=110,
                retirement_config=HistoricalRetirementConfig(seconds_below_floor=3),
                pool_states=[same_second_drain],
            )
            self.assertIsNone(trajectory)
            self.assertEqual(status["first_uncovered_epoch"], 102)
            connection.close()

    def test_coverage_does_not_certify_planned_fetches(self):
        with tempfile.TemporaryDirectory() as directory:
            connection = connect(Path(directory) / "test.sqlite")
            connection.execute("INSERT INTO graduated_mints(mint,pool,migrated_at_utc,migrated_epoch,source) "
                               "VALUES('mint','pool','1970-01-01T00:00:00Z',0,'test')")
            window_id = connection.execute(
                "INSERT INTO enrichment_windows(policy_version,mint,pool,trigger_epoch,"
                "start_epoch,end_epoch_exclusive,decision_eligible_epoch,selection_reason,"
                "estimated_transactions,max_transactions,priority) "
                "VALUES('wanted','mint','pool',100,0,1000,100,'test',10,10,1)"
            ).lastrowid
            def ledger(**kwargs):
                return load_coverage(connection, "mint", ("wanted",), 0, 1000, **kwargs)
            self.assertFalse(ledger().complete(100, 500))
            self.assertTrue(ledger(verified_archive_windows={window_id}).complete(100, 500))
            connection.execute("INSERT INTO enrichment_window_scans(window_id,status) VALUES(?,'complete')", (window_id,))
            self.assertTrue(ledger().complete(100, 500))
            connection.close()

    def test_bundle_timeline_updates_without_replaying_future_events(self) -> None:
        timeline = BundleTimeline(
            total_supply=1_000.0,
            launch_supply_pct=20.0,
            wallet_count=1,
            complete_through_epoch=500,
            initial_balances={"account": 200.0},
            balance_events=[(200, 2, 0, "sig", "account", 125.0)],
        )
        self.assertEqual(timeline.estimate(199).remaining_supply_pct, 20.0)
        self.assertEqual(timeline.estimate(200).remaining_supply_pct, 12.5)
        self.assertEqual(
            timeline.estimate(300).recently_sold_or_transferred_pct, 7.5
        )

    def test_zero_activity_buckets_certify_gaps(self) -> None:
        ledger = CoverageLedger([(0, 300)], [(0, 5), (300, 0), (600, 7)])
        self.assertTrue(ledger.complete(10, 599))
        self.assertFalse(ledger.complete(10, 601))

    def test_current_gate_is_recomputed_after_legacy_seed(self) -> None:
        rows = [swap(100 + i, "buy", 100.0) for i in range(100)]
        rows += [swap(200 + i, "sell", 120.0) for i in range(20)]
        rows += [swap(220, "buy", 2_500.0)]
        rows.sort(key=lambda row: row.order_key)
        ledger = CoverageLedger([(-200, 1_000)], [])
        activation = find_activation(
            rows, 200, 1_000_000_000.0, ledger, HistoricalGateConfig()
        )
        self.assertIsNotNone(activation)
        assert activation is not None
        self.assertGreaterEqual(activation.buy_share, 0.48)
        self.assertGreaterEqual(activation.rolling_buy_usd, 10_000.0)

    def test_gate_requires_proven_five_minute_history(self) -> None:
        rows = [swap(400 + i, "buy", 2_000.0) for i in range(6)]
        ledger = CoverageLedger([(400, 1_000)], [])
        self.assertIsNone(find_activation(rows, 400, 1_000_000_000.0, ledger))

    def test_gate_uses_larger_of_absolute_and_market_cap_volume_floor(self) -> None:
        ledger = CoverageLedger([(-300, 1_000)], [])
        rows = [swap(100 + index, "buy", 1_000.0, 0.005) for index in range(15)]
        self.assertIsNone(
            find_activation(rows, 100, 1_000_000_000.0, ledger)
        )
        rows.extend(
            swap(115 + index, "buy", 1_000.0, 0.005) for index in range(10)
        )
        self.assertIsNotNone(
            find_activation(rows, 100, 1_000_000_000.0, ledger)
        )


if __name__ == "__main__":
    unittest.main()
