from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from decode_enrichment_windows import (
    CreditBudget,
    PlannedWindow,
    RpcCreditBudgetExceeded,
    decode_pool_state_with_reason,
    decode_swap,
    decode_swap_with_reason,
    fetch_window,
    initialize_scan,
    normalize_quote_mint,
    project_transaction_for_swap_decoder,
    store_page,
)
from ml_db import connect
from plan_enrichment_windows import (
    Bucket,
    Policy,
    plan_information_mint,
    plan_mint,
    selected_as_stable_control,
)


MINT = "Mint111111111111111111111111111111111111111"
POOL = "Pool111111111111111111111111111111111111111"
TRADER = "Trader1111111111111111111111111111111111111"
WSOL = "So11111111111111111111111111111111111111112"
NATIVE_SOL_SENTINEL = "11111111111111111111111111111111"


class EnrichmentPlannerTests(unittest.TestCase):
    def test_v4_keeps_launch_but_not_hours_of_dead_grind(self) -> None:
        policy = Policy(
            information_sampling=True,
            stable_control_fraction=0.0,
            expansion_continuation_fraction=1.0,
        )
        buckets = [
            Bucket(1_000, 200), Bucket(1_300, 180),
            Bucket(1_600, 180), Bucket(1_900, 80), Bucket(2_200, 20),
        ] + [Bucket(2_500 + offset * 300, 3) for offset in range(20)]
        windows = plan_information_mint(MINT, POOL, 1_000, buckets, [], policy)
        self.assertEqual(windows[0].start_epoch, 1_000)
        # The deceleration and five-minute outcome tail are retained, but the
        # subsequent multi-hour three-transaction grind is not.
        self.assertLessEqual(windows[-1].end_epoch_exclusive, 3_100)
        self.assertLess(windows[-1].end_epoch_exclusive, buckets[-1].epoch)
        self.assertIn("information_deceleration", windows[-1].selection_reason)

    def test_v4_reopens_after_a_hard_gap_with_causal_preroll(self) -> None:
        policy = Policy(information_sampling=True, stable_control_fraction=0.0)
        buckets = [Bucket(1_000, 100), Bucket(1_300, 10), Bucket(5_000, 120)]
        windows = plan_information_mint(MINT, POOL, 1_000, buckets, [], policy)
        self.assertEqual(len(windows), 2)
        reopened = windows[1]
        self.assertEqual(reopened.start_epoch, 4_700)
        self.assertEqual(reopened.trigger_epoch, 5_300)
        self.assertEqual(reopened.decision_eligible_epoch, 5_300)
        self.assertEqual(reopened.end_epoch_exclusive, 5_600)
        self.assertEqual(reopened.selection_reason, "information_hard_gap_reactivation")

    def test_v4_stable_controls_are_deterministic_and_outcome_independent(self) -> None:
        first = [
            selected_as_stable_control(MINT, 1_000 + index * 300, 0.10)
            for index in range(1_000)
        ]
        second = [
            selected_as_stable_control(MINT, 1_000 + index * 300, 0.10)
            for index in range(1_000)
        ]
        self.assertEqual(first, second)
        self.assertGreater(sum(first), 60)
        self.assertLess(sum(first), 140)

    def test_v4_post_trigger_data_is_never_marked_decision_eligible(self) -> None:
        policy = Policy(information_sampling=True, stable_control_fraction=0.0)
        buckets = [Bucket(1_000, 100), Bucket(1_300, 100), Bucket(4_000, 200)]
        windows = plan_information_mint(MINT, POOL, 1_000, buckets, [], policy)
        reopened = windows[-1]
        self.assertLess(reopened.start_epoch, reopened.decision_eligible_epoch)
        self.assertGreater(reopened.end_epoch_exclusive, reopened.decision_eligible_epoch)

    def test_v4_normal_activity_noise_does_not_create_contraction_episode(self) -> None:
        policy = Policy(information_sampling=True, stable_control_fraction=0.0)
        buckets = [
            Bucket(1_000, 40), Bucket(1_300, 25), Bucket(1_600, 45),
            Bucket(1_900, 22), Bucket(2_200, 35), Bucket(2_500, 20),
        ]
        windows = plan_information_mint(MINT, POOL, 1_000, buckets, [], policy)
        self.assertFalse(any(
            "information_deceleration" in row.selection_reason for row in windows
        ))

    def test_v4_sustained_expansion_is_one_episode_until_real_contraction(self) -> None:
        policy = Policy(information_sampling=True, stable_control_fraction=0.0)
        buckets = [
            Bucket(1_000, 20), Bucket(1_300, 25), Bucket(1_600, 200),
            Bucket(1_900, 240), Bucket(2_200, 220), Bucket(2_500, 90),
            Bucket(2_800, 70),
        ]
        windows = plan_information_mint(MINT, POOL, 1_000, buckets, [], policy)
        reasons = "+".join(row.selection_reason for row in windows)
        self.assertEqual(reasons.count("information_acceleration"), 1)
        self.assertEqual(reasons.count("information_deceleration"), 1)

    def test_v4_samples_sustained_expansion_middle_once(self) -> None:
        policy = Policy(
            information_sampling=True,
            stable_control_fraction=0.0,
            expansion_continuation_fraction=1.0,
        )
        buckets = [Bucket(1_000, 20), Bucket(1_300, 20), Bucket(1_600, 200)]
        buckets.extend(Bucket(1_900 + index * 300, 180) for index in range(8))
        windows = plan_information_mint(MINT, POOL, 1_000, buckets, [], policy)
        reasons = "+".join(row.selection_reason for row in windows)
        self.assertEqual(reasons.count("information_expansion_continuation"), 1)

    def test_launch_is_always_planned_and_small_noise_does_not_retrigger(self) -> None:
        policy = Policy(reactivation_min_transactions=50)
        buckets = [
            Bucket(1_000, 80),
            Bucket(1_300, 35),
            Bucket(1_600, 10),
            Bucket(4_000, 20),
        ]
        windows = plan_mint(MINT, POOL, 1_000, buckets, [], policy)
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0].selection_reason, "migration_launch")
        self.assertEqual(windows[0].decision_eligible_epoch, 1_000)

    def test_hard_gap_reactivation_is_causal_and_has_preroll(self) -> None:
        policy = Policy(reactivation_min_transactions=50, max_reactivations_per_mint=2)
        buckets = [
            Bucket(1_000, 100),
            Bucket(1_300, 20),
            Bucket(1_600, 3),
            Bucket(5_000, 120),
            Bucket(5_300, 90),
        ]
        windows = plan_mint(MINT, POOL, 1_000, buckets, [], policy)
        self.assertEqual(len(windows), 2)
        reactivation = windows[1]
        self.assertEqual(reactivation.trigger_epoch, 5_300)
        self.assertEqual(reactivation.start_epoch, 5_000)
        self.assertEqual(reactivation.decision_eligible_epoch, 5_300)
        self.assertEqual(reactivation.selection_reason, "hard_gap_reactivation")

    def test_overlapping_activity_trigger_merges_with_launch(self) -> None:
        policy = Policy(initial_window_seconds=600, reactivation_min_transactions=50)
        buckets = [Bucket(1_000, 100), Bucket(1_300, 1_000), Bucket(1_600, 900)]
        windows = plan_mint(MINT, POOL, 1_000, buckets, [], policy)
        self.assertEqual(len(windows), 1)

    def test_v2_launch_runs_until_activity_becomes_quiet(self) -> None:
        policy = Policy(
            max_window_seconds=0,
            launch_until_quiet=True,
            max_reactivations_per_mint=0,
        )
        buckets = [Bucket(1_000 + offset * 300, 100) for offset in range(15)]
        windows = plan_mint(MINT, POOL, 1_000, buckets, [], policy)
        self.assertEqual(len(windows), 1)
        self.assertGreater(windows[0].end_epoch_exclusive, 1_000 + 3_600)

    def test_v2_stratification_spreads_budget_across_full_campaign(self) -> None:
        policy = Policy(
            max_window_seconds=0,
            launch_until_quiet=True,
            stratify_large_windows=True,
            initial_max_transactions=500,
            stratified_slice_transactions=100,
            max_reactivations_per_mint=0,
        )
        buckets = [Bucket(1_000 + offset * 300, 1_000) for offset in range(12)]
        windows = plan_mint(MINT, POOL, 1_000, buckets, [], policy)
        self.assertEqual(len(windows), 5)
        self.assertEqual(sum(row.max_transactions for row in windows), 500)
        self.assertEqual(windows[0].start_epoch, 1_000)
        self.assertGreaterEqual(windows[-1].start_epoch, 1_000 + 10 * 300)

    def test_v2_can_reopen_more_than_four_later_campaigns(self) -> None:
        policy = Policy(
            max_window_seconds=0,
            launch_until_quiet=True,
            max_reactivations_per_mint=1_000_000,
        )
        buckets = [Bucket(1_000, 100)] + [
            Bucket(4_000 + offset * 3_000, 100) for offset in range(6)
        ]
        windows = plan_mint(MINT, POOL, 1_000, buckets, [], policy)
        self.assertEqual(len(windows), 7)

    def test_v3_keeps_oversized_active_campaign_contiguous(self) -> None:
        policy = Policy(
            max_window_seconds=0,
            launch_until_quiet=True,
            stratify_large_windows=False,
            initial_max_transactions=100,
            max_reactivations_per_mint=1_000_000,
        )
        buckets = [Bucket(1_000 + offset * 300, 1_000) for offset in range(12)]
        windows = plan_mint(MINT, POOL, 1_000, buckets, [], policy)
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0].estimated_transactions, 12_000)
        self.assertGreater(windows[0].estimated_transactions, windows[0].max_transactions)


class DecoderTests(unittest.TestCase):
    def synthetic_buy(self) -> dict:
        return {
            "blockTime": 1_234,
            "slot": 99,
            "transaction": {
                "signatures": ["sig-buy"],
                "message": {
                    "accountKeys": [
                        {"pubkey": TRADER, "signer": True},
                        {"pubkey": POOL, "signer": False},
                        {"pubkey": "trader-token", "signer": False},
                        {"pubkey": "trader-sol", "signer": False},
                    ]
                },
            },
            "meta": {
                "err": None,
                "preTokenBalances": [
                    self.balance(1, MINT, POOL, "1000"),
                    self.balance(2, MINT, TRADER, "0"),
                    self.balance(1, WSOL, POOL, "10"),
                    self.balance(3, WSOL, TRADER, "5"),
                ],
                "postTokenBalances": [
                    self.balance(1, MINT, POOL, "900"),
                    self.balance(2, MINT, TRADER, "100"),
                    self.balance(1, WSOL, POOL, "11"),
                    self.balance(3, WSOL, TRADER, "4"),
                ],
            },
        }

    @staticmethod
    def balance(index: int, mint: str, owner: str, value: str) -> dict:
        return {
            "accountIndex": index,
            "mint": mint,
            "owner": owner,
            "uiTokenAmount": {"uiAmountString": value},
        }

    def test_decodes_pool_balance_buy_and_actual_trader(self) -> None:
        swap = decode_swap(self.synthetic_buy(), MINT, POOL, WSOL)
        self.assertIsNotNone(swap)
        assert swap is not None
        self.assertEqual(swap.side, "buy")
        self.assertEqual(swap.token_amount, 100)
        self.assertEqual(swap.quote_amount, 1)
        self.assertEqual(swap.execution_price_quote, 0.01)
        self.assertAlmostEqual(swap.pool_mid_price_quote or 0.0, 0.011111111111111112)
        self.assertEqual(swap.pool_token_reserve, 900)
        self.assertEqual(swap.pool_quote_reserve, 11)
        self.assertEqual(swap.trader, TRADER)

    def test_compact_projection_preserves_every_swap_decoder_output(self) -> None:
        payload = self.synthetic_buy()
        payload["transactionIndex"] = 7
        payload["meta"]["logMessages"] = ["large irrelevant log payload"] * 100
        original = decode_swap(payload, MINT, POOL, WSOL)
        projected_payload = project_transaction_for_swap_decoder(payload)
        projected = decode_swap(projected_payload, MINT, POOL, WSOL)
        self.assertEqual(projected, original)
        self.assertEqual(projected_payload["transactionIndex"], 7)
        self.assertEqual(projected_payload["archiveProjection"], "swap-decoder-input-v1")
        self.assertNotIn("logMessages", projected_payload["meta"])

    def test_native_sol_sentinel_decodes_through_wsol_balances(self) -> None:
        swap = decode_swap(
            self.synthetic_buy(), MINT, POOL, NATIVE_SOL_SENTINEL
        )
        self.assertIsNotNone(swap)
        assert swap is not None
        self.assertEqual(swap.side, "buy")
        self.assertEqual(swap.quote_mint, WSOL)
        self.assertEqual(swap.quote_amount, 1)

    def test_quote_normalization_is_narrow(self) -> None:
        self.assertEqual(normalize_quote_mint(NATIVE_SOL_SENTINEL), WSOL)
        self.assertEqual(normalize_quote_mint(WSOL), WSOL)
        self.assertEqual(normalize_quote_mint("some-other-mint"), "some-other-mint")

    def test_native_sol_sentinel_decodes_sell(self) -> None:
        payload = self.synthetic_buy()
        payload["transaction"]["signatures"] = ["sig-sell"]
        payload["meta"]["preTokenBalances"], payload["meta"]["postTokenBalances"] = (
            payload["meta"]["postTokenBalances"],
            payload["meta"]["preTokenBalances"],
        )
        swap = decode_swap(payload, MINT, POOL, NATIVE_SOL_SENTINEL)
        self.assertIsNotNone(swap)
        assert swap is not None
        self.assertEqual(swap.side, "sell")
        self.assertEqual(swap.quote_mint, WSOL)

    def test_native_sol_sentinel_without_wsol_remains_unsupported(self) -> None:
        payload = self.synthetic_buy()
        for field in ("preTokenBalances", "postTokenBalances"):
            payload["meta"][field] = [
                row for row in payload["meta"][field] if row["mint"] != WSOL
            ]
        swap, reason = decode_swap_with_reason(
            payload, MINT, POOL, NATIVE_SOL_SENTINEL
        )
        self.assertIsNone(swap)
        self.assertEqual(reason, "missing_quote_pool_leg")

    def test_liquidity_removal_updates_pool_state_without_becoming_a_swap(self) -> None:
        payload = self.synthetic_buy()
        payload["transaction"]["signatures"] = ["sig-remove-liquidity"]
        # Both reserves fall together: this is liquidity removal, not a sell.
        payload["meta"]["postTokenBalances"][0]["uiTokenAmount"]["uiAmountString"] = "0"
        payload["meta"]["postTokenBalances"][2]["uiTokenAmount"]["uiAmountString"] = "0"
        swap, swap_reason = decode_swap_with_reason(payload, MINT, POOL, WSOL)
        state, state_reason = decode_pool_state_with_reason(payload, MINT, POOL, WSOL)
        self.assertIsNone(swap)
        self.assertIn(swap_reason, {"non_swap_flow", "missing_quote_pool_leg"})
        self.assertEqual(state_reason, "decoded_pool_state")
        assert state is not None
        self.assertEqual(state.token_reserve, 0.0)
        self.assertEqual(state.quote_reserve, 0.0)

    def test_unsupported_transaction_gets_an_explicit_reason(self) -> None:
        payload = self.synthetic_buy()
        payload["meta"]["preTokenBalances"] = []
        payload["meta"]["postTokenBalances"] = []
        swap, reason = decode_swap_with_reason(payload, MINT, POOL, WSOL)
        self.assertIsNone(swap)
        self.assertEqual(reason, "missing_token_pool_leg")

    def test_every_retry_attempt_is_charged_against_the_hard_cap(self) -> None:
        budget = CreditBudget(100)
        budget.begin_request_group()
        budget.charge_attempt()
        budget.charge_attempt()
        self.assertEqual(budget.end_request_group(), 100)
        budget.begin_request_group()
        with self.assertRaises(RpcCreditBudgetExceeded):
            budget.charge_attempt()

    def test_complete_mode_exhausts_pagination_beyond_legacy_db_cap(self) -> None:
        class FakeRpc:
            def __init__(self, budget: CreditBudget, responses: list[dict]) -> None:
                self.budget = budget
                self.responses = responses

            def call(self, method: str, params: list) -> dict:
                self.budget.charge_attempt()
                return self.responses.pop(0)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ml.sqlite"
            conn = connect(path)
            conn.execute(
                """
                INSERT INTO graduated_mints (
                    mint,pool,quote_mint,migrated_at_utc,migrated_epoch,source
                ) VALUES (?,?,?,?,?,?)
                """,
                (MINT, POOL, WSOL, "1970-01-01T00:16:40Z", 1_000, "test"),
            )
            cursor = conn.execute(
                """
                INSERT INTO enrichment_windows (
                    policy_version,mint,pool,trigger_epoch,start_epoch,
                    end_epoch_exclusive,decision_eligible_epoch,selection_reason,
                    estimated_transactions,max_transactions,priority
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
                """,
                ("complete-test", MINT, POOL, 1_000, 1_000, 2_000, 1_000,
                 "test", 2, 1, 1),
            )
            window_id = int(cursor.lastrowid)
            conn.commit()
            conn.close()
            first = self.synthetic_buy()
            first["blockTime"] = 1_100
            first["transactionIndex"] = 0
            second = self.synthetic_buy()
            second["blockTime"] = 1_101
            second["transactionIndex"] = 0
            second["transaction"]["signatures"] = ["sig-buy-2"]
            budget = CreditBudget(1_000)
            rpc = FakeRpc(
                budget,
                [
                    {"data": [first], "paginationToken": "next"},
                    {"data": [second], "paginationToken": None},
                ],
            )
            result = fetch_window(
                path,
                rpc,  # type: ignore[arg-type]
                PlannedWindow(
                    id=window_id, mint=MINT, pool=POOL, quote_mint=WSOL,
                    start_epoch=1_000, end_epoch_exclusive=2_000,
                    estimated_transactions=2, priority=1,
                    pagination_token=None, transactions_fetched=0, pages=0,
                ),
                budget,
            )
            self.assertEqual(result["status"], "complete")
            self.assertEqual(result["transactions"], 2)
            check = connect(path)
            scan = check.execute(
                "SELECT status, transactions_fetched, pages FROM enrichment_window_scans "
                "WHERE window_id=?", (window_id,),
            ).fetchone()
            self.assertEqual(tuple(scan), ("complete", 2, 2))
            check.close()

    def test_schema_round_trips_compressed_transaction(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ml.sqlite"
            conn = connect(path)
            names = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            self.assertIn("enrichment_windows", names)
            self.assertIn("exact_transactions", names)
            self.assertIn("exact_swaps", names)
            self.assertIn("enrichment_window_pages", names)
            self.assertIn("exact_transaction_decode_audits", names)
            payload = json.dumps(self.synthetic_buy(), sort_keys=True).encode()
            compressed = zlib.compress(payload)
            self.assertEqual(zlib.decompress(compressed), payload)

    def test_fail_closed_verifier_accepts_a_fully_reconciled_page(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ml.sqlite"
            conn = connect(path)
            migrated_epoch = 1_787_544_000  # 2026-08-24 EDT
            conn.execute(
                """
                INSERT INTO graduated_mints (
                    mint,pool,quote_mint,migrated_at_utc,migrated_epoch,source
                ) VALUES (?,?,?,?,?,?)
                """,
                (MINT, POOL, WSOL, "2026-08-24T04:00:00Z", migrated_epoch, "test"),
            )
            cursor = conn.execute(
                """
                INSERT INTO enrichment_windows (
                    policy_version,mint,pool,trigger_epoch,start_epoch,
                    end_epoch_exclusive,decision_eligible_epoch,selection_reason,
                    estimated_transactions,max_transactions,priority
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    "test-policy", MINT, POOL, migrated_epoch, migrated_epoch,
                    migrated_epoch + 300, migrated_epoch, "test", 1, 100, 1,
                ),
            )
            window_id = int(cursor.lastrowid)
            conn.commit()
            conn.close()
            initialize_conn = connect(path)
            initialize_scan(initialize_conn, window_id)
            initialize_conn.close()

            payload = self.synthetic_buy()
            payload["blockTime"] = migrated_epoch + 1
            swap, reason = decode_swap_with_reason(payload, MINT, POOL, WSOL)
            assert swap is not None
            window = PlannedWindow(
                id=window_id,
                mint=MINT,
                pool=POOL,
                quote_mint=WSOL,
                start_epoch=migrated_epoch,
                end_epoch_exclusive=migrated_epoch + 300,
                estimated_transactions=1,
                priority=1,
                pagination_token=None,
                transactions_fetched=0,
                pages=0,
            )
            store_page(
                path, window, [payload], [swap], {"sig-buy": reason},
                0, None, None, 50, True,
            )
            result = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).with_name("verify_enrichment_decode.py")),
                    "--ml-db", str(path),
                    "--policy-version", "test-policy",
                    "--start-date", "2026-08-24",
                    "--days", "1",
                    "--verify-blobs", "all",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(json.loads(result.stdout)["verified"])
            tamper = connect(path)
            tamper.execute(
                """
                UPDATE exact_transaction_decode_audits
                SET status='unsupported', reason='test_parser_gap'
                """
            )
            tamper.commit()
            tamper.close()
            failed = subprocess.run(
                result.args,
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("unsupported_decode_audits", failed.stdout)


if __name__ == "__main__":
    unittest.main()
