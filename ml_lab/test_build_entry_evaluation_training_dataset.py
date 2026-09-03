from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from build_entry_evaluation_training_dataset import BIN_COUNT, TARGET_NAMES, build


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


def episode(episode_id: int, mint: str, start: str, end: str) -> dict:
    bins = []
    for index in range(BIN_COUNT):
        bins.append(
            {
                "start_offset_seconds": index * 15,
                "transactions": 1 if index in (0, 15) else 0,
                "buy_count": 1 if index == 0 else 0,
                "sell_count": 1 if index == 15 else 0,
                "buy_usd": 100 if index == 0 else 0,
                "sell_usd": 50 if index == 15 else 0,
                "net_usd": 100 if index == 0 else -50 if index == 15 else 0,
                "buy_share": 1.0 if index == 0 else 0.0 if index == 15 else None,
                "open_price_usd": 1.0 if index in (0, 15) else None,
                "high_price_usd": 1.1 if index in (0, 15) else None,
                "low_price_usd": 0.9 if index in (0, 15) else None,
                "close_price_usd": 1.05 if index in (0, 15) else None,
            }
        )
    return {
        "candidate": {
            "id": episode_id, "run_id": 2, "mint": mint, "symbol": "T",
            "price_usd": 1.0, "mcap_usd": 200_000, "liquidity_usd": 20_000,
            "volume_5m_usd": 12_000, "buy_sell_ratio": 1.5,
            "price_change_5m_pct": 10, "promotion_rank": 3, "promotion_window": 1,
        },
        "observation": {
            "start": start, "end": end, "coin_observation_points": 3,
            "endpoint_shortfall_seconds": 10, "endpoint_within_60s": True,
            "maximum_price_gap_seconds": 30,
            "exact_flow": {
                "bins_15s": bins, "transactions": 2, "buy_count": 1, "sell_count": 1,
                "buy_usd": 100, "sell_usd": 50, "net_usd": 50, "buy_share": 2 / 3,
                "largest_transaction_share": 2 / 3, "return": 0.05,
                "open_price_usd": 1.0, "high_price_usd": 1.1,
                "low_price_usd": 0.9, "close_price_usd": 1.05,
            },
            "market_snapshots": [
                {"observed_at": start, "price_usd": 1.0, "mcap_usd": 200_000,
                 "buy_volume_5m_usd": 10_000, "sell_volume_5m_usd": 8_000},
                {"observed_at": end, "price_usd": 1.05, "mcap_usd": 210_000,
                 "buy_volume_5m_usd": 14_000, "sell_volume_5m_usd": 7_000},
            ],
        },
    }


def outcome(episode_id: int, mint: str, epoch: int) -> dict:
    return {
        "candidate_episode_id": episode_id, "run_id": 2, "mint": mint, "symbol": "T",
        "start_epoch": epoch, "end_epoch_exclusive": epoch + 1800,
        "baseline": {"epoch": epoch - 1, "method": "last_decoded_swap_during_four_minute_observation"},
        "source_protocol": "pumpswap", "price_quality": {"status": "trusted"},
        "metrics": {"mfe": 1.0, "mae": -0.2, "terminal_return": 0.4, "peak_minute": 7},
    }


class EntryEvaluationDatasetTests(unittest.TestCase):
    def test_preserves_bin_order_targets_missingness_and_campaign_split(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            episodes_path, outcomes_path, output = root / "episodes.jsonl", root / "outcomes.jsonl", root / "training"
            starts = [
                (1, "mint-a", "2026-08-20T00:00:00+00:00", "2026-08-20T00:04:00+00:00", 1787184240),
                (2, "mint-a", "2026-08-20T00:10:00+00:00", "2026-08-20T00:14:00+00:00", 1787184840),
                (3, "mint-a", "2026-08-20T02:00:00+00:00", "2026-08-20T02:04:00+00:00", 1787191440),
                (4, "mint-b", "2026-08-23T00:00:00+00:00", "2026-08-23T00:04:00+00:00", 1787443440),
                (5, "mint-c", "2026-08-24T00:00:00+00:00", "2026-08-24T00:04:00+00:00", 1787529840),
                (6, "mint-d", "2026-08-26T00:00:00+00:00", "2026-08-26T00:04:00+00:00", 1787702640),
            ]
            write_jsonl(episodes_path, [episode(row[0], row[1], row[2], row[3]) for row in starts])
            write_jsonl(outcomes_path, [outcome(row[0], row[1], row[4]) for row in starts])
            summary = build(episodes_path, outcomes_path, output)
            data = np.load(output / "dataset.npz")
            names = json.loads((output / "feature_names.json").read_text())
            metadata = [json.loads(line) for line in (output / "metadata.jsonl").read_text().splitlines()]
            self.assertEqual(summary["rows"], 4)
            self.assertEqual(data["X"].shape, (4, len(names)))
            self.assertEqual(data["y"].shape, (4, len(TARGET_NAMES)))
            np.testing.assert_allclose(data["y"][0], [1.0, -0.2, 0.4, 7.0, 420.0])
            self.assertLess(names.index("bin_00_transactions"), names.index("bin_15_transactions"))
            self.assertTrue(np.isnan(data["X"]).any())
            self.assertEqual(data["candidate_episode_id"].tolist(), [1, 4, 5, 6])
            self.assertEqual(metadata[0]["campaign_id"], metadata[0]["leakage_group_id"])
            np.testing.assert_allclose(data["sample_weight"], np.ones(4))
            by_campaign = {}
            for row in metadata:
                by_campaign.setdefault(row["campaign_id"], set()).add(row["split"])
            self.assertTrue(all(len(splits) == 1 for splits in by_campaign.values()))
            self.assertEqual(set(data["split_code"].tolist()), {0, 1, 2})

    def test_keeps_only_first_recorded_candidate_per_mint(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            episodes_path, outcomes_path = root / "episodes.jsonl", root / "outcomes.jsonl"
            starts = [
                (1, "mint-a", "2026-08-20T00:00:00+00:00", "2026-08-20T00:04:00+00:00", 1787184240),
                (2, "mint-a", "2026-08-20T00:01:30+00:00", "2026-08-20T00:05:30+00:00", 1787184330),
            ]
            write_jsonl(episodes_path, [episode(row[0], row[1], row[2], row[3]) for row in starts])
            write_jsonl(outcomes_path, [outcome(row[0], row[1], row[4]) for row in starts])
            summary = build(episodes_path, outcomes_path, root / "training")
            data = np.load(root / "training" / "dataset.npz")
            self.assertEqual(summary["rows"], 1)
            self.assertEqual(summary["later_observations_excluded"], 1)
            self.assertEqual(summary["overlap_flagged_rows"], 0)
            self.assertEqual(summary["overlap_suppressed_rows"], 0)
            self.assertEqual(data["candidate_episode_id"].tolist(), [1])

    def test_rejects_identity_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            episodes_path, outcomes_path = root / "episodes.jsonl", root / "outcomes.jsonl"
            write_jsonl(episodes_path, [episode(1, "mint-a", "2026-08-01T00:00:00+00:00", "2026-08-01T00:04:00+00:00")])
            write_jsonl(outcomes_path, [outcome(1, "wrong-mint", 1785542640)])
            with self.assertRaisesRegex(ValueError, "identity mismatch"):
                build(episodes_path, outcomes_path, root / "training")


if __name__ == "__main__":
    unittest.main()
